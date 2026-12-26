import Foundation

public struct DiscoveredDevice: Identifiable, Decodable {
    public var id: String { ip }
    public let ip: String
    public let name: String
}

private final class LanSelfSignedTLSDelegate: NSObject, URLSessionDelegate {
    private func isPrivateLanHost(_ host: String) -> Bool {
        if host == "localhost" || host == "127.0.0.1" || host == "::1" { return true }
        if host.hasPrefix("192.168.") || host.hasPrefix("10.") || host.hasPrefix("169.254.") { return true }
        if host.hasPrefix("172.") {
            let parts = host.split(separator: ".")
            if parts.count == 4, let second = Int(parts[1]), (16...31).contains(second) {
                return true
            }
        }
        return false
    }

    func urlSession(
        _ session: URLSession,
        didReceive challenge: URLAuthenticationChallenge,
        completionHandler: @escaping (URLSession.AuthChallengeDisposition, URLCredential?) -> Void
    ) {
        if challenge.protectionSpace.authenticationMethod == NSURLAuthenticationMethodServerTrust,
           let trust = challenge.protectionSpace.serverTrust,
           isPrivateLanHost(challenge.protectionSpace.host) {
            completionHandler(.useCredential, URLCredential(trust: trust))
            return
        }
        completionHandler(.performDefaultHandling, nil)
    }
}

@MainActor
public final class CasterApiClient: ObservableObject {
    @Published public var statusMessage: String = "Enter your server URL & PIN, then scan or control your TV."

    private let session: URLSession

    public init() {
        let config = URLSessionConfiguration.default
        config.httpCookieAcceptPolicy = .always
        config.httpShouldSetCookies = true
        config.timeoutIntervalForRequest = 10
        self.session = URLSession(configuration: config, delegate: LanSelfSignedTLSDelegate(), delegateQueue: nil)
    }

    private func requestJSON(
        serverBase: String,
        method: String,
        path: String,
        body: [String: Any]? = nil
    ) async throws -> [String: Any] {
        let trimmed = serverBase.trimmingCharacters(in: .whitespacesAndNewlines).trimmingCharacters(in: CharacterSet(charactersIn: "/"))
        guard let url = URL(string: trimmed + path) else {
            throw URLError(.badURL)
        }
        var req = URLRequest(url: url)
        req.httpMethod = method
        req.setValue("application/json", forHTTPHeaderField: "Accept")
        if method == "POST" {
            req.setValue("application/json", forHTTPHeaderField: "Content-Type")
            req.httpBody = try JSONSerialization.data(withJSONObject: body ?? [:])
        }
        let (data, response) = try await session.data(for: req)
        let httpCode = (response as? HTTPURLResponse)?.statusCode ?? 0
        let obj = (try? JSONSerialization.jsonObject(with: data) as? [String: Any]) ?? [:]
        guard (200...299).contains(httpCode) else {
            let errText = (obj["error"] as? String) ?? "HTTP \(httpCode)"
            throw NSError(domain: "CasterAPI", code: httpCode, userInfo: [NSLocalizedDescriptionKey: errText])
        }
        return obj
    }

    public func authenticatePin(serverBase: String, pin: String) async {
        do {
            let res = try await requestJSON(serverBase: serverBase, method: "POST", path: "/api/auth/pin", body: ["pin": pin])
            statusMessage = (res["ok"] as? Bool == true) ? "Unlocked Phone Remote!" : "PIN rejected."
        } catch {
            statusMessage = "PIN error: \(error.localizedDescription)"
        }
    }

    public func discoverDevices(serverBase: String, deviceType: String) async -> [DiscoveredDevice] {
        statusMessage = "Scanning LAN for \(deviceType)..."
        do {
            let res = try await requestJSON(serverBase: serverBase, method: "GET", path: "/api/discover?device=\(deviceType)")
            guard let raw = res["devices"] as? [[String: Any]] else {
                statusMessage = "No \(deviceType) devices found."
                return []
            }
            let list = raw.compactMap { item -> DiscoveredDevice? in
                guard let ip = item["ip"] as? String else { return nil }
                return DiscoveredDevice(ip: ip, name: (item["name"] as? String) ?? ip)
            }
            statusMessage = list.first.map { "Found \($0.name) (\($0.ip))" } ?? "No \(deviceType) devices found."
            return list
        } catch {
            statusMessage = "Scan error: \(error.localizedDescription)"
            return []
        }
    }

    public func castUrl(serverBase: String, deviceType: String, targetIp: String, url: String) async {
        statusMessage = "Casting..."
        do {
            let res = try await requestJSON(
                serverBase: serverBase,
                method: "POST",
                path: "/api/cast",
                body: [
                    "url": url,
                    "device_type": deviceType,
                    "target_ip": targetIp,
                    "roku_ip": targetIp,
                    "extractor_mode": "auto",
                    "native_app": deviceType == "roku",
                ]
            )
            let title = (res["title"] as? String) ?? url
            statusMessage = "Casting \"\(title)\"!"
        } catch {
            statusMessage = "Cast error: \(error.localizedDescription)"
        }
    }

    public func sendKeypress(serverBase: String, deviceType: String, targetIp: String, key: String) async {
        guard !targetIp.trimmingCharacters(in: .whitespaces).isEmpty else {
            statusMessage = "Enter or scan a device IP first."
            return
        }
        do {
            _ = try await requestJSON(
                serverBase: serverBase,
                method: "POST",
                path: "/api/keypress",
                body: [
                    "device_type": deviceType,
                    "target_ip": targetIp,
                    "roku_ip": targetIp,
                    "key": key,
                ]
            )
            statusMessage = "Sent \(key) to \(deviceType) (\(targetIp))."
        } catch {
            statusMessage = "Error: \(error.localizedDescription)"
        }
    }

    public func launchRokuApp(serverBase: String, targetIp: String, appKey: String) async {
        do {
            let res = try await requestJSON(
                serverBase: serverBase,
                method: "POST",
                path: "/api/roku/launch",
                body: ["target_ip": targetIp, "roku_ip": targetIp, "app": appKey]
            )
            let app = (res["app"] as? String) ?? appKey
            statusMessage = "Launched \(app) on Roku."
        } catch {
            statusMessage = "Launch error: \(error.localizedDescription)"
        }
    }

    public func sendRokuText(serverBase: String, targetIp: String, text: String) async {
        do {
            _ = try await requestJSON(
                serverBase: serverBase,
                method: "POST",
                path: "/api/roku/text",
                body: ["target_ip": targetIp, "roku_ip": targetIp, "text": text]
            )
            statusMessage = "Typed \"\(text)\" on Roku."
        } catch {
            statusMessage = "Text error: \(error.localizedDescription)"
        }
    }

    public func stopStream(serverBase: String) async {
        do {
            _ = try await requestJSON(serverBase: serverBase, method: "POST", path: "/api/stream/stop", body: [:])
            statusMessage = "Stopped active stream."
        } catch {
            statusMessage = "Stop error: \(error.localizedDescription)"
        }
    }
}
