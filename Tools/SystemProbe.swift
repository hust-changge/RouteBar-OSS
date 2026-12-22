// Manual integration probe. Receives only test domains and the expected IP on stdin.
// Office hosts are used solely for local CFNetwork proxy lookup; never contact them.
import Foundation
import CFNetwork

struct Inputs: Decodable {
    let expected: String
    let domains: [String]
}
let input = try JSONDecoder().decode(Inputs.self,from:FileHandle.standardInput.readDataToEndOfFile())
guard let settings = CFNetworkCopySystemProxySettings()?.takeRetainedValue() else { exit(2) }
func lookup(_ scheme: String, _ host: String, direct: Bool) -> Bool {
    guard let url=URL(string: scheme+"://"+host+"/"),
          let result=CFNetworkCopyProxiesForURL(url as CFURL, settings).takeRetainedValue() as? [[String:Any]],
          let first=result.first else { return false }
    let type=first[kCFProxyTypeKey as String] as? String
    if direct { return type == kCFProxyTypeNone as String }
    return (first[kCFProxyHostNameKey as String] as? String) == "127.0.0.1" &&
           (first[kCFProxyPortNumberKey as String] as? Int) == 17895
}
let passed = input.domains.filter { lookup("https",$0,direct:true) }
let web = ["http","https"].allSatisfy { lookup($0,"www.cloudflare.com",direct:false) }
print("CFNetwork uses gateway=\(web) local exceptions=\(passed.count)/\(input.domains.count)")
guard web else { exit(3) }
final class Collector: NSObject, URLSessionTaskDelegate, @unchecked Sendable {
    var proxy = false
    func urlSession(_ session: URLSession, task: URLSessionTask, didFinishCollecting metrics: URLSessionTaskMetrics) {
        proxy = metrics.transactionMetrics.contains { $0.isProxyConnection }
    }
}
let delegate = Collector()
let config = URLSessionConfiguration.ephemeral
config.timeoutIntervalForRequest=8
config.timeoutIntervalForResource=10
let session = URLSession(configuration:config,delegate:delegate,delegateQueue:nil)
let done = DispatchSemaphore(value:0)
var success = false
session.dataTask(with: URL(string:"https://www.cloudflare.com/cdn-cgi/trace")!) { data,_,_ in
    let lines = String(data:data ?? Data(),encoding:.utf8)?.components(separatedBy:.newlines) ?? []
    success = lines.contains("ip="+input.expected) && lines.contains("loc=US")
    done.signal()
}.resume()
guard done.wait(timeout:.now()+12) == .success else { exit(4) }
print("URLSession used proxy=\(delegate.proxy) matches US home=\(success)")
exit(success && delegate.proxy && passed.count==input.domains.count ? 0 : 1)
