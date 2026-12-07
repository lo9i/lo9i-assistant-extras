// The Wi-Fi helper: reads Wi-Fi with CoreWLAN and prints it as JSON. macOS shows network names (SSIDs) only to an
// app the user allowed Location Services, so this is an app of its own ("WiFi Radar", wifi.py builds it) that lo9i's
// plugin starts with `open`: then macOS asks about it, and the permission is its own, not lo9i's.
//
//   WiFi Radar scan|current [--ask]
//
// prints one JSON object: {"location": status, "interface": {...}, "networks": [...]} (networks only for scan).
// With --ask, when the user hasn't been asked yet, it asks and waits for the answer.
import CoreLocation
import CoreWLAN
import Foundation

final class Location: NSObject, CLLocationManagerDelegate {
    let manager = CLLocationManager()

    override init() {
        super.init()
        manager.delegate = self
    }

    var status: String {
        switch manager.authorizationStatus {
        case .authorizedAlways: return "authorized"
        case .denied: return CLLocationManager.locationServicesEnabled() ? "denied" : "off"
        case .restricted: return "restricted"
        case .notDetermined: return "not_determined"
        @unknown default: return "authorized"
        }
    }

    /// Asks the user, and waits up to `seconds` for the answer.
    func ask(seconds: Double) {
        guard manager.authorizationStatus == .notDetermined else { return }
        manager.requestWhenInUseAuthorization()
        let until = Date().addingTimeInterval(seconds)
        while manager.authorizationStatus == .notDetermined && Date() < until {
            RunLoop.main.run(until: Date().addingTimeInterval(0.2))
        }
    }

    func locationManagerDidChangeAuthorization(_ manager: CLLocationManager) {}
}

// The strongest first: a network that offers several is named by the best it offers.
let securities: [(CWSecurity, String)] = [
    (.wpa3Enterprise, "WPA3 Enterprise"),
    (.wpa3Personal, "WPA3 Personal"),
    (.wpa3Transition, "WPA2/WPA3 Personal"),
    (.wpa2Enterprise, "WPA2 Enterprise"),
    (.wpa2Personal, "WPA2 Personal"),
    (.wpaEnterpriseMixed, "WPA/WPA2 Enterprise"),
    (.wpaPersonalMixed, "WPA/WPA2 Personal"),
    (.wpaEnterprise, "WPA Enterprise"),
    (.wpaPersonal, "WPA Personal"),
    (.dynamicWEP, "Dynamic WEP"),
    (.WEP, "WEP"),
    (.OWE, "Enhanced Open"),
    (.oweTransition, "Enhanced Open"),
    (.none, "open"),
]

func security(of network: CWNetwork) -> String {
    securities.first { network.supportsSecurity($0.0) }?.1 ?? "unknown"
}

func name(of security: CWSecurity) -> String? {
    if security == .unknown { return nil }
    return securities.first { $0.0 == security }?.1 ?? "unknown"
}

func band(_ channel: CWChannel?) -> String? {
    switch channel?.channelBand {
    case .band2GHz: return "2.4GHz"
    case .band5GHz: return "5GHz"
    case .band6GHz: return "6GHz"
    default: return nil
    }
}

func width(_ channel: CWChannel?) -> Int? {
    switch channel?.channelWidth {
    case .width20MHz: return 20
    case .width40MHz: return 40
    case .width80MHz: return 80
    case .width160MHz: return 160
    default: return nil
    }
}

func describe(_ network: CWNetwork) -> [String: Any?] {
    [
        "ssid": network.ssid,
        "bssid": network.bssid,
        "rssi": network.rssiValue,
        "noise": network.noiseMeasurement,
        "channel": network.wlanChannel?.channelNumber,
        "band": band(network.wlanChannel),
        "width_mhz": width(network.wlanChannel),
        "security": security(of: network),
    ]
}

func describe(_ interface: CWInterface) -> [String: Any?] {
    let associated = interface.wlanChannel() != nil && interface.rssiValue() != 0
    return [
        "name": interface.interfaceName,
        "power": interface.powerOn(),
        "connected": associated,
        "ssid": interface.ssid(),
        "bssid": interface.bssid(),
        "rssi": associated ? interface.rssiValue() : nil,
        "noise": associated ? interface.noiseMeasurement() : nil,
        "channel": interface.wlanChannel()?.channelNumber,
        "band": band(interface.wlanChannel()),
        "width_mhz": width(interface.wlanChannel()),
        "tx_rate_mbps": associated ? interface.transmitRate() : nil,
        "security": name(of: interface.security()),
    ]
}

func clean(_ object: [String: Any?]) -> [String: Any] {
    object.compactMapValues { $0 }
}

func emit(_ object: [String: Any]) -> Never {
    let data = (try? JSONSerialization.data(withJSONObject: object, options: [.sortedKeys])) ?? Data("{}".utf8)
    FileHandle.standardOutput.write(data)
    FileHandle.standardOutput.write(Data("\n".utf8))
    exit(0)
}

let arguments = CommandLine.arguments.dropFirst()
let command = arguments.first ?? ""
guard command == "scan" || command == "current" else {
    emit(["error": "usage: WiFi Radar scan|current [--ask]"])
}
let location = Location()
if arguments.contains("--ask") {
    location.ask(seconds: 45)
}
guard let interface = CWWiFiClient.shared().interface() else {
    emit(["error": "This Mac has no Wi-Fi interface."])
}
var result: [String: Any] = ["location": location.status, "interface": clean(describe(interface))]
if command == "scan" {
    if !interface.powerOn() {
        result["networks"] = [] as [Any]
        emit(result)
    }
    do {
        let networks = try interface.scanForNetworks(withName: nil)
        result["networks"] = networks.map { clean(describe($0)) }
    } catch {
        result["error"] = "The Wi-Fi scan failed: \(error.localizedDescription)"
    }
}
emit(result)
