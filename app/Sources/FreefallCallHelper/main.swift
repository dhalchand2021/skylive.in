// freefall-call-helper: a hidden WKWebView that owns one WebRTC call.
//
// The Python brain does the signaling with `codex app-server` and talks to this
// helper over stdin/stdout JSON lines. The WebView carries the microphone, the
// speaker, and the `oai-events` data channel, because WebKit's WebRTC stacks
// complete handshakes that a pure Python stack may not.
//
// Commands in (one JSON object per line):
//   {"cmd":"offer","silent":true|false}
//   {"cmd":"answer","sdp":"..."}
//   {"cmd":"event","event":{...}}
//   {"cmd":"close"}
// Lines out:
//   {"type":"ready"}
//   {"type":"offer","sdp":"..."}
//   {"type":"event","event":{...}}
//   {"type":"error","message":"..."}

import AppKit
import Foundation
import Network
import WebKit

var outHandle = FileHandle.standardOutput

func emit(_ obj: [String: Any]) {
    guard let data = try? JSONSerialization.data(withJSONObject: obj) else { return }
    outHandle.write(data)
    outHandle.write(Data("\n".utf8))
}

// The page runs on a loopback URL so WebKit treats it as a secure context and
// allows getUserMedia. The server counts requests and closes after the page
// has loaded once.
let pageHTML = """
<!doctype html>
<html><head><meta charset="utf-8"><title>Freefall Call</title></head><body>
<script>
window.__ffPC = null;
window.__ffDC = null;
window.__ffStream = null;
function post(obj) {
  window.webkit.messageHandlers.call.postMessage(obj);
}
async function __ffOffer(silent) {
  try {
  if (!window.__ffPC) {
    const pc = new RTCPeerConnection();
    window.__ffPC = pc;
    let track = null;
    if (silent) {
      const ctx = new AudioContext();
      const dest = ctx.createMediaStreamDestination();
      const osc = ctx.createOscillator();
      const gain = ctx.createGain();
      gain.gain.value = 0;
      osc.connect(gain); gain.connect(dest); osc.start();
      track = dest.stream.getAudioTracks()[0];
    } else {
      const ms = await navigator.mediaDevices.getUserMedia({audio: true});
      window.__ffStream = ms;
      track = ms.getAudioTracks()[0];
    }
    pc.addTrack(track);
    const dc = pc.createDataChannel('oai-events');
    window.__ffDC = dc;
    window.__ffQueue = [];
    dc.onopen = () => {
      post({type: 'dcopen'});
      for (const ev of window.__ffQueue.splice(0)) dc.send(JSON.stringify(ev));
    };
    dc.onmessage = (e) => {
      try { post({type: 'event', event: JSON.parse(e.data)}); }
      catch (err) { post({type: 'error', message: 'bad data channel message'}); }
    };
    pc.ontrack = (e) => {
      const el = document.createElement('audio');
      el.autoplay = true;
      el.srcObject = e.streams[0] || new MediaStream([e.track]);
      document.body.appendChild(el);
      el.play().catch(() => {});
    };
    pc.onconnectionstatechange = () => post({type: 'pcstate', state: pc.connectionState});
  }
  const pc = window.__ffPC;
  await pc.setLocalDescription(await pc.createOffer());
  await new Promise((resolve) => {
    if (pc.iceGatheringState === 'complete') return resolve();
    const t = setTimeout(resolve, 3000);
    pc.addEventListener('icegatheringstatechange', () => {
      if (pc.iceGatheringState === 'complete') { clearTimeout(t); resolve(); }
    });
  });
  post({type: 'offer', sdp: pc.localDescription.sdp});
  return 'ok';
  } catch (e) {
    post({type: 'error', message: 'offer: ' + e});
    return 'error';
  }
}
function __ffAnswer(sdp) {
  window.__ffPC.setRemoteDescription({type: 'answer', sdp: sdp})
    .then(() => post({type: 'answered'}))
    .catch((e) => post({type: 'error', message: 'answer: ' + e}));
  return 'ok';
}
function __ffSend(event) {
  if (window.__ffDC && window.__ffDC.readyState === 'open') {
    window.__ffDC.send(JSON.stringify(event));
    return 'ok';
  }
  if (window.__ffDC) {
    (window.__ffQueue = window.__ffQueue || []).push(event);
    return 'queued';
  }
  return 'channel missing';
}
function __ffClose() {
  try { window.__ffDC && window.__ffDC.close(); } catch (e) {}
  try { window.__ffPC && window.__ffPC.close(); } catch (e) {}
  return 'ok';
}
post({type: 'page'});
</script>
</body></html>
"""

final class Bridge: NSObject, WKScriptMessageHandler, WKUIDelegate {
    var webView: WKWebView!

    func userContentController(_ controller: WKUserContentController,
                               didReceive message: WKScriptMessage) {
        guard let body = message.body as? [String: Any], let type = body["type"] as? String else { return }
        if type == "offer", let sdp = body["sdp"] as? String {
            emit(["type": "offer", "sdp": sdp])
        } else if type == "event", let ev = body["event"] {
            emit(["type": "event", "event": ev])
        } else if type == "error" {
            emit(["type": "error", "message": body["message"] as? String ?? "page error"])
        } else if type == "page" {
            emit(["type": "ready"])
        }
        // dcopen and pcstate are progress only. The caller sees real events.
    }

    func webView(_ webView: WKWebView,
                 requestMediaCapturePermissionFor origin: WKSecurityOrigin,
                 initiatedByFrame frame: WKFrameInfo,
                 type: WKMediaCaptureType,
                 decisionHandler: @escaping (WKPermissionDecision) -> Void) {
        decisionHandler(.grant)
    }

    func runOffer(silent: Bool) {
        // The trailing 1 keeps the Promise out of the evaluateJavaScript
        // result, which WKWebView cannot hand back. The SDP arrives through
        // the message handler instead.
        let js = "window.__ffOffer(\(silent)); 1"
        webView.evaluateJavaScript(js) { result, error in
            _ = result
            if let error = error {
                emit(["type": "error", "message": "offer failed: \(error.localizedDescription)"])
            }
        }
    }

    func runAnswer(sdp: String) {
        guard let data = try? JSONSerialization.data(withJSONObject: [sdp]),
              let list = String(data: data, encoding: .utf8) else { return }
        let inner = String(list.dropFirst().dropLast())
        webView.evaluateJavaScript("window.__ffAnswer(\(inner))") { _, error in
            if let error = error {
                emit(["type": "error", "message": "answer failed: \(error.localizedDescription)"])
            }
        }
    }

    func runEvent(_ event: Any) {
        guard let data = try? JSONSerialization.data(withJSONObject: event),
              let json = String(data: data, encoding: .utf8) else { return }
        webView.evaluateJavaScript("window.__ffSend(\(json))") { result, error in
            if let error = error {
                emit(["type": "error", "message": "send failed: \(error.localizedDescription)"])
            } else if let note = result as? String, note != "ok", note != "queued" {
                emit(["type": "error", "message": "send: \(note)"])
            }
        }
    }

    func runClose() {
        webView.evaluateJavaScript("window.__ffClose()") { _, _ in }
    }
}

let app = NSApplication.shared
app.setActivationPolicy(.accessory)
app.activate()

let bridge = Bridge()
let config = WKWebViewConfiguration()
let content = WKUserContentController()
content.add(bridge, name: "call")
config.userContentController = content
let webView = WKWebView(frame: NSRect(x: 20, y: 20, width: 1, height: 1),
                        configuration: config)
bridge.webView = webView
webView.uiDelegate = bridge
let window = NSWindow(contentRect: NSRect(x: 20, y: 20, width: 1, height: 1),
                      styleMask: [.borderless], backing: .buffered, defer: false)
window.contentView = webView
window.orderFrontRegardless()

var served = false
let listener = try! NWListener(using: NWParameters.tcp, on: NWEndpoint.Port.any)
listener.newConnectionHandler = { connection in
    connection.start(queue: .main)
    connection.receive(minimumIncompleteLength: 1, maximumLength: 65536) { data, _, _, _ in
        guard !served else { connection.cancel(); return }
        served = true
        _ = data
        let head = "HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nContent-Length: \(pageHTML.utf8.count)\r\nConnection: close\r\n\r\n"
        connection.send(content: Data((head + pageHTML).utf8), completion: .contentProcessed { _ in
            connection.cancel()
        })
    }
}
listener.stateUpdateHandler = { state in
    if case .ready = state, let port = listener.port {
        let url = URL(string: "http://127.0.0.1:\(port)/")!
        webView.load(URLRequest(url: url))
    }
}
listener.start(queue: .main)

// Read stdin on a background thread and hop to the main queue for WebKit work.
Thread {
    while let line = readLine(strippingNewline: true) {
        guard let data = line.data(using: .utf8),
              let obj = try? JSONSerialization.jsonObject(with: data) as? [String: Any],
              let cmd = obj["cmd"] as? String else { continue }
        DispatchQueue.main.async {
            switch cmd {
            case "offer":
                bridge.runOffer(silent: obj["silent"] as? Bool == true)
            case "answer":
                if let sdp = obj["sdp"] as? String { bridge.runAnswer(sdp: sdp) }
            case "event":
                if let event = obj["event"] { bridge.runEvent(event) }
            case "close":
                bridge.runClose()
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.2) { exit(0) }
            default:
                emit(["type": "error", "message": "unknown command \(cmd)"])
            }
        }
    }
    exit(0)
}.start()

app.run()
