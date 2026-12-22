//! A single embedded document, owned by the window's STA. No HTTP server,
//! browser profile sharing, host objects or JavaScript string evaluation.

use std::{path::PathBuf, sync::mpsc};

use serde_json::Value;
use webview2_com::{
    CreateCoreWebView2ControllerCompletedHandler, CreateCoreWebView2EnvironmentCompletedHandler,
    DownloadStartingEventHandler, LaunchingExternalUriSchemeEventHandler, Microsoft::Web::WebView2::Win32::*,
    NavigationStartingEventHandler, NewWindowRequestedEventHandler, PermissionRequestedEventHandler,
    WebMessageReceivedEventHandler, WebResourceRequestedEventHandler, take_pwstr, wait_with_pump,
};
use windows::{
    Win32::{
        Foundation::{E_POINTER, HWND, RECT},
        UI::WindowsAndMessaging::GetClientRect,
    },
    core::{Error, HSTRING, Interface, PCWSTR, PWSTR, w},
};

pub(super) struct Panel {
    controller: ICoreWebView2Controller,
    view: ICoreWebView2,
}

impl Drop for Panel {
    fn drop(&mut self) {
        // SAFETY: this is the creating STA. Close also detaches all handlers.
        unsafe {
            let _ = self.controller.Close();
        }
    }
}

impl Panel {
    pub(super) fn new(parent: HWND, html: &str) -> Result<Self, String> {
        let folder = PathBuf::from(std::env::var_os("LOCALAPPDATA").ok_or("LOCALAPPDATA unavailable")?)
            .join("Freefall")
            .join("WebView2");
        std::fs::create_dir_all(&folder).map_err(|e| format!("Freefall WebView2 profile: {e}"))?;
        Self::open(parent, html, HSTRING::from(folder.as_os_str()))
            .map_err(|e| format!("Freefall needs the Microsoft Edge WebView2 Runtime. {e}"))
    }

    fn open(parent: HWND, html: &str, profile: HSTRING) -> webview2_com::Result<Self> {
        // Pump only during startup, before the app starts processing tasks.
        // SAFETY: all COM calls and callbacks run on this STA. The parent
        // outlives the controller and the input strings live through each call.
        unsafe {
            let (tx, rx) = mpsc::channel();
            let created = CreateCoreWebView2EnvironmentCompletedHandler::create(Box::new(move |hr, env| {
                let _ = tx.send(hr.and_then(|_| env.ok_or_else(|| Error::from(E_POINTER))));
                Ok(())
            }));
            CreateCoreWebView2EnvironmentWithOptions(PCWSTR::null(), &profile, None, &created)?;
            let env = wait_with_pump(rx)??;

            let (tx, rx) = mpsc::channel();
            let created = CreateCoreWebView2ControllerCompletedHandler::create(Box::new(move |hr, ctrl| {
                let _ = tx.send(hr.and_then(|_| ctrl.ok_or_else(|| Error::from(E_POINTER))));
                Ok(())
            }));
            env.CreateCoreWebView2Controller(parent, &created)?;
            let controller = wait_with_pump(rx)??;
            let view = controller.CoreWebView2()?;
            let panel = Self { controller, view };
            panel.configure(env)?;
            panel.resize(parent);
            panel.controller.SetIsVisible(true)?;
            panel.view.NavigateToString(&HSTRING::from(html))?;
            Ok(panel)
        }
    }

    fn configure(&self, env: ICoreWebView2Environment) -> windows::core::Result<()> {
        // SAFETY: out parameters are local, webview strings are released by
        // take_pwstr and the event closures own their data until Close.
        unsafe {
            self.controller
                .cast::<ICoreWebView2Controller4>()?
                .SetAllowExternalDrop(false)?;
            let view = self.view.cast::<ICoreWebView2_22>()?;
            let settings = view.Settings()?.cast::<ICoreWebView2Settings6>()?;
            settings.SetIsScriptEnabled(true)?;
            settings.SetIsWebMessageEnabled(true)?;
            settings.SetAreHostObjectsAllowed(false)?;
            settings.SetAreBrowserAcceleratorKeysEnabled(false)?;
            settings.SetAreDefaultContextMenusEnabled(false)?;
            settings.SetAreDefaultScriptDialogsEnabled(false)?;
            settings.SetAreDevToolsEnabled(false)?;
            settings.SetIsPasswordAutosaveEnabled(false)?;
            settings.SetIsGeneralAutofillEnabled(false)?;
            settings.SetIsStatusBarEnabled(false)?;
            settings.SetIsBuiltInErrorPageEnabled(false)?;
            settings.SetIsSwipeNavigationEnabled(false)?;

            // NavigateToString supplies the first and only document before user
            // interaction. Edge can describe the request as an inline data URL
            // while the actual sender origin below is always about:blank.
            let mut token = 0;
            let mut first = true;
            view.add_NavigationCompleted(
                &webview2_com::NavigationCompletedEventHandler::create(Box::new(|_, args| {
                    if super::testing()
                        && let Some(args) = args
                    {
                        let mut ok = windows::core::BOOL::default();
                        args.IsSuccess(&mut ok)?;
                        eprintln!("navigation completed {ok:?}");
                    }
                    Ok(())
                })),
                &mut token,
            )?;
            view.add_NavigationStarting(
                &NavigationStartingEventHandler::create(Box::new(move |_, args| {
                    if let Some(args) = args {
                        let mut uri = PWSTR::null();
                        args.Uri(&mut uri)?;
                        let name = take_pwstr(uri);

                        let allow = first
                            && (name == "about:blank" || name.starts_with("data:text/html;charset=utf-8;base64,"));
                        first = false;
                        if !allow {
                            args.SetCancel(true)?;
                        }
                    }
                    Ok(())
                })),
                &mut token,
            )?;
            view.add_FrameNavigationStarting(
                &NavigationStartingEventHandler::create(Box::new(|_, args| {
                    if let Some(args) = args {
                        args.SetCancel(true)?;
                    }
                    Ok(())
                })),
                &mut token,
            )?;
            view.add_NewWindowRequested(
                &NewWindowRequestedEventHandler::create(Box::new(|_, args| {
                    if let Some(args) = args {
                        args.SetHandled(true)?;
                    }
                    Ok(())
                })),
                &mut token,
            )?;
            view.add_LaunchingExternalUriScheme(
                &LaunchingExternalUriSchemeEventHandler::create(Box::new(|_, args| {
                    if let Some(args) = args {
                        args.SetCancel(true)?;
                    }
                    Ok(())
                })),
                &mut token,
            )?;
            view.add_DownloadStarting(
                &DownloadStartingEventHandler::create(Box::new(|_, args| {
                    if let Some(args) = args {
                        args.SetCancel(true)?;
                    }
                    Ok(())
                })),
                &mut token,
            )?;
            view.add_PermissionRequested(
                &PermissionRequestedEventHandler::create(Box::new(|_, args| {
                    if let Some(args) = args {
                        args.SetState(COREWEBVIEW2_PERMISSION_STATE_DENY)?;
                    }
                    Ok(())
                })),
                &mut token,
            )?;

            // The panel has no external assets. Reject network requests in
            // the host in addition to the document's content security policy.
            view.AddWebResourceRequestedFilterWithRequestSourceKinds(
                w!("*"),
                COREWEBVIEW2_WEB_RESOURCE_CONTEXT_ALL,
                COREWEBVIEW2_WEB_RESOURCE_REQUEST_SOURCE_KINDS_ALL,
            )?;
            view.add_WebResourceRequested(
                &WebResourceRequestedEventHandler::create(Box::new(move |_, args| {
                    if let Some(args) = args {
                        let denied = env.CreateWebResourceResponse(None, 403, w!("Forbidden"), w!(""))?;
                        args.SetResponse(&denied)?;
                    }
                    Ok(())
                })),
                &mut token,
            )?;
            view.add_WebMessageReceived(
                &WebMessageReceivedEventHandler::create(Box::new(|_, args| {
                    let Some(args) = args else { return Ok(()) };
                    let mut source = PWSTR::null();
                    args.Source(&mut source)?;
                    let name = take_pwstr(source);

                    if name != "about:blank" {
                        return Ok(());
                    }
                    let mut message = PWSTR::null();
                    args.WebMessageAsJson(&mut message)?;
                    let message = take_pwstr(message);
                    if message.len() <= 128 * 1024
                        && let Ok(value @ Value::Object(_)) = serde_json::from_str(&message)
                    {
                        // Never show a modal prompt or pump the queue in a
                        // WebView2 callback. The window consumes this later.
                        if super::testing() {
                            eprintln!("received {}", value["type"]);
                        }
                        super::enqueue_web(value);
                    }
                    Ok(())
                })),
                &mut token,
            )?;
        }
        Ok(())
    }

    pub(super) fn resize(&self, parent: HWND) {
        // SAFETY: the controller takes a copy of the physical client rect.
        unsafe {
            let mut bounds = RECT::default();
            if GetClientRect(parent, &mut bounds).is_ok() {
                let _ = self.controller.SetBounds(bounds);
            }
        }
    }

    pub(super) fn post(&self, value: &Value) {
        // SAFETY: JSON is delivered as data to the one embedded document.
        unsafe {
            let result = self.view.PostWebMessageAsJson(&HSTRING::from(value.to_string()));
            if super::testing() {
                eprintln!("sent {} {:?}", value["event"], result);
            }
        }
    }

    pub(super) fn focus(&self) {
        // SAFETY: requested by the owning window's UI thread.
        unsafe {
            let _ = self.controller.MoveFocus(COREWEBVIEW2_MOVE_FOCUS_REASON_PROGRAMMATIC);
        }
    }
}
