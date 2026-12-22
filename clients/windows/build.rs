//! Build a single local WebView2 document, with no server or file:// access.
use std::{env, fs, path::PathBuf};

fn inline_font(bytes: &[u8]) -> String {
    const A: &[u8] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut result = String::new();
    for b in bytes.chunks(3) {
        let v = u32::from_be_bytes([0, b[0], *b.get(1).unwrap_or(&0), *b.get(2).unwrap_or(&0)]);
        for i in 0..4 {
            result.push(if i > b.len() {
                '='
            } else {
                A[((v >> (18 - i * 6)) & 63) as usize] as char
            });
        }
    }
    result
}

fn main() {
    println!("cargo:rerun-if-changed=panel");
    let read = |file: &str| fs::read_to_string(format!("panel/{file}")).unwrap();
    let mut html = read("index.html");
    let mut css = String::new();
    let mut js = String::new();
    for name in ["buttons-send-message-v11", "sound-toggle", "password-input", "copy"] {
        let package = |f| read(&format!("sl/{name}/{f}"));
        let doc = package("index.html");
        let body = doc.split_once("<body>").unwrap().1.split_once("</body>").unwrap().0;
        let part = body
            .split("<p class=\"example-note\"")
            .next()
            .unwrap()
            .replace("value=\"sample-word\"", "value=\"\" maxlength=\"2048\"")
            .replace("Demo password", "API key")
            .replace("Sample text only. There is no sign-in.", "Windows Credential Manager")
            .replace("type=\"checkbox\" checked", "type=\"checkbox\"")
            .replace("data-checked=\"true\"", "data-checked=\"false\"");
        let marker = format!("<!--{name}-->");
        assert!(html.contains(&marker));
        html = html.replace(&marker, &part);
        for line in package("buttons.css").lines().filter(|l| !l.contains("@font-face")) {
            css.push_str(line);
            css.push('\n');
        }
        js.push_str(&package("buttons.js"));
        js.push_str("\n;\n");
    }
    let font = inline_font(&fs::read("panel/sl/copy/instrument-sans-variable.woff2").unwrap());
    css.push_str(&format!("@font-face{{font-family:'Instrument Sans';src:url(data:font/woff2;base64,{font});font-weight:400 700;font-display:swap}}\n"));
    css.push_str(&read("panel.css"));
    js.push_str(&read("panel.js"));
    html = html.replace("/*panel-css*/", &css).replace("/*panel-js*/", &js);
    assert!(html.len() < 1_000_000);
    let out = PathBuf::from(env::var_os("OUT_DIR").unwrap());
    fs::write(out.join("panel.html"), html).unwrap();
}
