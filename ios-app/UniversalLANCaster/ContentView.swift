import SwiftUI

public struct ContentView: View {
    @StateObject private var api = CasterApiClient()

    @AppStorage("server_url") private var serverUrl = "http://192.168.1.100:8088"
    @AppStorage("pin") private var pin = ""
    @AppStorage("device_type") private var deviceType = "roku"
    @AppStorage("target_ip") private var targetIp = ""

    @State private var videoUrl = ""
    @State private var rokuText = ""

    private let devices = [
        ("roku", "Roku"),
        ("chromecast", "Cast"),
        ("appletv", "Apple TV"),
        ("firetv", "Fire TV"),
    ]

    public init() {}

    public var body: some View {
        NavigationStack {
            ScrollView {
                VStack(spacing: 16) {
                    // Server connection card
                    GroupBox("Server Connection") {
                        VStack(spacing: 10) {
                            TextField("Server URL (http or https)", text: $serverUrl)
                                .textInputAutocapitalization(.never)
                                .autocorrectionDisabled()
                                .textFieldStyle(.roundedBorder)
                            HStack {
                                SecureField("4-digit PIN", text: $pin)
                                    .keyboardType(.numberPad)
                                    .textFieldStyle(.roundedBorder)
                                Button("Unlock") {
                                    Task { await api.authenticatePin(serverBase: serverUrl, pin: pin) }
                                }
                                .buttonStyle(.borderedProminent)
                            }
                        }
                    }

                    // Device selector & IP
                    GroupBox("Target Device") {
                        VStack(spacing: 10) {
                            Picker("Device", selection: $deviceType) {
                                ForEach(devices, id: \.0) { id, label in
                                    Text(label).tag(id)
                                }
                            }
                            .pickerStyle(.segmented)

                            HStack {
                                TextField("TV IP Address", text: $targetIp)
                                    .keyboardType(.decimalPad)
                                    .textFieldStyle(.roundedBorder)
                                Button("Scan") {
                                    Task {
                                        let found = await api.discoverDevices(serverBase: serverUrl, deviceType: deviceType)
                                        if let first = found.first {
                                            targetIp = first.ip
                                        }
                                    }
                                }
                                .buttonStyle(.bordered)
                            }
                        }
                    }

                    // Cast URL card
                    GroupBox("Cast Web URL / Live Stream") {
                        VStack(spacing: 10) {
                            TextField("https://...", text: $videoUrl)
                                .textInputAutocapitalization(.never)
                                .autocorrectionDisabled()
                                .textFieldStyle(.roundedBorder)
                            HStack {
                                Button("Cast to TV") {
                                    Task { await api.castUrl(serverBase: serverUrl, deviceType: deviceType, targetIp: targetIp, url: videoUrl) }
                                }
                                .buttonStyle(.borderedProminent)
                                Button("Stop") {
                                    Task { await api.stopStream(serverBase: serverUrl) }
                                }
                                .buttonStyle(.bordered)
                            }
                        }
                    }

                    // Native physical-style remote
                    GroupBox("\(deviceType.uppercased()) Remote") {
                        VStack(spacing: 12) {
                            HStack(spacing: 14) {
                                remoteBtn("Back", key: "Back")
                                remoteBtn("⏻", key: "Power", tint: .red)
                                remoteBtn("Home", key: "Home")
                            }

                            let dpadTint: Color = (deviceType == "roku") ? .purple : .secondary
                            remoteBtn("▲", key: "Up", tint: dpadTint)
                            HStack(spacing: 12) {
                                remoteBtn("◀", key: "Left", tint: dpadTint)
                                remoteBtn("OK", key: "Select", tint: dpadTint)
                                remoteBtn("▶", key: "Right", tint: dpadTint)
                            }
                            remoteBtn("▼", key: "Down", tint: dpadTint)

                            HStack(spacing: 12) {
                                remoteBtn("⏪", key: "Rev")
                                remoteBtn("⏯", key: "Play", tint: .accentColor)
                                remoteBtn("⏩", key: "Fwd")
                            }
                            HStack(spacing: 12) {
                                remoteBtn("Vol −", key: "VolumeDown")
                                remoteBtn("Mute", key: "VolumeMute")
                                remoteBtn("Vol +", key: "VolumeUp")
                            }

                            if deviceType == "roku" {
                                HStack(spacing: 8) {
                                    channelBtn("Netflix", app: "netflix", color: .red)
                                    channelBtn("YouTube", app: "youtube", color: .red)
                                    channelBtn("Disney+", app: "disneyplus", color: .blue)
                                    channelBtn("Tubi", app: "tubi", color: .orange)
                                }
                                HStack {
                                    TextField("Type on Roku keyboard...", text: $rokuText)
                                        .textFieldStyle(.roundedBorder)
                                    Button("Send") {
                                        let txt = rokuText
                                        guard !txt.isEmpty else { return }
                                        rokuText = ""
                                        Task { await api.sendRokuText(serverBase: serverUrl, targetIp: targetIp, text: txt) }
                                    }
                                    .buttonStyle(.borderedProminent)
                                }
                            }
                        }
                        .frame(maxWidth: .infinity)
                        .padding(.vertical, 6)
                    }

                    // Status bar
                    Text(api.statusMessage)
                        .font(.footnote)
                        .foregroundStyle(.secondary)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(10)
                        .background(Color(.secondarySystemBackground), in: RoundedRectangle(cornerRadius: 10))
                }
                .padding()
            }
            .navigationTitle("LAN Stream Caster")
        }
    }

    private func remoteBtn(_ title: String, key: String, tint: Color? = nil) -> some View {
        Button(title) {
            Task { await api.sendKeypress(serverBase: serverUrl, deviceType: deviceType, targetIp: targetIp, key: key) }
        }
        .buttonStyle(.borderedProminent)
        .tint(tint ?? Color(.tertiarySystemFill))
    }

    private func channelBtn(_ title: String, app: String, color: Color) -> some View {
        Button(title) {
            Task { await api.launchRokuApp(serverBase: serverUrl, targetIp: targetIp, appKey: app) }
        }
        .font(.caption.bold())
        .buttonStyle(.borderedProminent)
        .tint(color)
    }
}
