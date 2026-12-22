// One-shot helper. Key material never leaves this process. The parent passes
// data and its purpose on stdin and receives only an ID and the result on stdout.
import Darwin
import Foundation
import CryptoKit
import Security

private enum Failure: Error { case unavailable, invalid }

private struct VaultKey {
    let key: SymmetricKey
    let id: Data

    init(_ bytes: Data) throws {
        guard bytes.count == 32 else { throw Failure.unavailable }
        key = SymmetricKey(data: bytes)
        id = Data(SHA256.hash(data: bytes))
    }

    func transform(_ data: Data, purpose: Data, seal: Bool) throws -> Data {
        let aad = Data("org.routebar.vault.v1\0".utf8) + purpose
        if seal {
            let box = try AES.GCM.seal(data, using: key, authenticating: aad)
            guard let combined = box.combined else { throw Failure.invalid }
            return combined
        }
        let box = try AES.GCM.SealedBox(combined: data)
        return try AES.GCM.open(box, using: key, authenticating: aad)
    }
}

// An ad-hoc signed CLI has no provisioned data-protection access group.
// SecItem defaults to the local file-based user keychain. Never enable sync.
private struct LocalItem {
    let account: String
    var query: [String: Any] {
        [kSecClass as String: kSecClassGenericPassword,
         kSecAttrService as String: "org.routebar.vault.v1",
         kSecAttrAccount as String: account,
         kSecAttrSynchronizable as String: false]
    }

    func lookup() throws -> VaultKey? {
        var request = query
        request[kSecReturnData as String] = true
        request[kSecMatchLimit as String] = kSecMatchLimitOne
        var result: CFTypeRef?
        let code = SecItemCopyMatching(request as CFDictionary, &result)
        if code == errSecItemNotFound { return nil }
        guard code == errSecSuccess, let bytes = result as? Data else { throw Failure.unavailable }
        return try VaultKey(bytes)
    }

    func add() throws -> OSStatus {
        var bytes = Data(count: 32)
        let code = bytes.withUnsafeMutableBytes { ptr in
            SecRandomCopyBytes(kSecRandomDefault, ptr.count, ptr.baseAddress!)
        }
        guard code == errSecSuccess else { throw Failure.unavailable }
        var request = query
        request[kSecAttrLabel as String] = "RouteBar · Local vault"
        request[kSecValueData as String] = bytes
        return SecItemAdd(request as CFDictionary, nil)
    }

    func load(create: Bool) throws -> VaultKey {
        if let existing = try lookup() { return existing }
        guard create else { throw Failure.unavailable }
        // First writer wins. No code path updates or deletes a production key.
        let code = try add()
        guard code == errSecSuccess || code == errSecDuplicateItem,
              let saved = try lookup() else { throw Failure.unavailable }
        return saved
    }
}

@main private enum RouteBarVault {
    static func check(_ key: VaultKey) throws {
        let plain = Data("sample".utf8), purpose = Data("demo".utf8)
        let box = try key.transform(plain, purpose: purpose, seal: true)
        var corrupt = box
        corrupt[0] ^= 1
        guard try key.transform(box, purpose: purpose, seal: false) == plain,
              (try? key.transform(corrupt, purpose: purpose, seal: false)) == nil,
              (try? key.transform(box, purpose: plain, seal: false)) == nil else {
            throw Failure.invalid
        }
    }

    static func selfTest() throws {
        // Account chosen here, never by the caller. Only remove what we inserted.
        let test = LocalItem(account: "self-test-" + UUID().uuidString)
        guard try test.add() == errSecSuccess else { throw Failure.unavailable }
        let ok = (try? check(test.load(create: false))) != nil
        guard SecItemDelete(test.query as CFDictionary) == errSecSuccess,
              ok, try test.lookup() == nil else { throw Failure.unavailable }
    }

    static func pipe(_ fd: Int32) -> Bool {
        var info = stat()
        return fstat(fd, &info) == 0 && (info.st_mode & S_IFMT) == S_IFIFO
    }

    static func request() throws -> Data {
        var body = Data()
        while let next = try FileHandle.standardInput.read(upToCount: 65536), !next.isEmpty {
            guard body.count + next.count <= 33 * 1024 * 1024 else { throw Failure.invalid }
            body.append(next)
        }
        return body
    }

    static func run(_ action: String) throws {
        if action == "--crypto-test" {
            let key = SymmetricKey(size: .bits256)
            try check(VaultKey(key.withUnsafeBytes { Data($0) }))
            return
        }
        // For the macOS file-based keychain this process-wide switch is needed
        // to prevent login agents and background refreshes from opening dialogs.
        if action != "--authorize" {
            guard SecKeychainSetUserInteractionAllowed(false) == errSecSuccess else {
                throw Failure.unavailable
            }
        }
        if action == "--self-test" {
            try selfTest()
            return
        }
        let item = LocalItem(account: "local-data-key")
        guard pipe(STDIN_FILENO), pipe(STDOUT_FILENO) else { throw Failure.invalid }
        if action == "--authorize" {
            try FileHandle.standardOutput.write(contentsOf: item.load(create: false).id)
            return
        }
        guard ["open", "seal", "initial-seal"].contains(action) else { throw Failure.invalid }
        let input = try request()
        guard input.count >= 4 else { throw Failure.invalid }
        let length = Int(input[0]) * 256 + Int(input[1])
        guard (1...512).contains(length), input.count > 2 + length else { throw Failure.invalid }
        let purpose = input.subdata(in: 2..<(2 + length))
        let payload = input.subdata(in: (2 + length)..<input.count)
        let key = try item.load(create: action == "initial-seal")
        let result = try key.transform(payload, purpose: purpose, seal: action != "open")
        try FileHandle.standardOutput.write(contentsOf: key.id + result)
    }

    static func main() {
        guard CommandLine.arguments.count == 2, getuid() != 0 else { exit(1) }
        do { try run(CommandLine.arguments[1]) }
        catch { exit(1) }
    }
}
