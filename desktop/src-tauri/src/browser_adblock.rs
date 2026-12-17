//! Brave Shields for the integrated browser.
//!
//! This uses `adblock` (Brave's adblock-rust), the same rule engine that powers
//! Brave's native adblocker, with EasyList/EasyPrivacy and Brave's own filter
//! lists embedded in the binary. Requests are rejected inside WebView2 before
//! they reach the page, so advertisements, trackers and telemetry do not become
//! part of the page the model reads.

use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::OnceLock;

use adblock::engine::Engine;
use adblock::lists::{FilterSet, ParseOptions};
use adblock::request::Request;
use serde::Deserialize;
use tauri::Url;
use tauri::webview::PlatformWebview;
use webview2_com::{
    take_pwstr, ClearBrowsingDataCompletedHandler, Microsoft::Web::WebView2::Win32::*,
    WebResourceRequestedEventHandler,
};
use windows::core::{Interface, HSTRING, PWSTR};

static ENGINE: OnceLock<Engine> = OnceLock::new();
static BLOCKED: AtomicU64 = AtomicU64::new(0);

const FILTERS: &str = include_str!("../resources/browser-adblock-filters.txt");

#[derive(Deserialize)]
struct QueryRule {
    #[serde(default)]
    include: Vec<String>,
    #[serde(default)]
    exclude: Vec<String>,
    #[serde(default)]
    params: Vec<String>,
}

#[derive(Deserialize)]
struct DebounceRule {
    #[serde(default)]
    include: Vec<String>,
    #[serde(default)]
    exclude: Vec<String>,
    #[serde(default)]
    action: String,
    #[serde(default)]
    param: Option<String>,
    #[serde(default)]
    prepend_scheme: Option<String>,
}

static QUERY_RULES: OnceLock<Vec<QueryRule>> = OnceLock::new();
static DEBOUNCE_RULES: OnceLock<Vec<DebounceRule>> = OnceLock::new();

fn query_rules() -> &'static [QueryRule] {
    QUERY_RULES.get_or_init(|| {
        serde_json::from_str(include_str!("../resources/browser-shields-query-rules.json"))
            .unwrap_or_default()
    })
}

fn debounce_rules() -> &'static [DebounceRule] {
    DEBOUNCE_RULES.get_or_init(|| {
        serde_json::from_str(include_str!("../resources/browser-shields-debounce.json"))
            .unwrap_or_default()
    })
}

fn debounce_destination(url: &str) -> Option<String> {
    let parsed = Url::parse(url).ok()?;
    for rule in debounce_rules() {
        if rule.action != "redirect"
            || !rule.include.iter().any(|pattern| wildcard_match(pattern, url))
            || rule.exclude.iter().any(|pattern| wildcard_match(pattern, url))
        {
            continue;
        }
        let Some(param) = rule.param.as_deref() else { continue };
        let Some((_, value)) = parsed.query_pairs().find(|(key, _)| key == param) else {
            continue;
        };
        let mut destination = value.into_owned();
        if destination.starts_with("//") {
            let Some(scheme) = rule.prepend_scheme.as_deref() else { continue };
            destination = format!("{}:{}", scheme.trim_end_matches(':'), destination);
        } else if !destination.starts_with("http://") && !destination.starts_with("https://") {
            let Some(scheme) = rule.prepend_scheme.as_deref() else { continue };
            destination = format!("{}://{}", scheme.trim_end_matches(':'), destination.trim_start_matches('/'));
        }
        let Ok(destination) = Url::parse(&destination) else { continue };
        if matches!(destination.scheme(), "http" | "https") {
            return Some(destination.to_string());
        }
    }
    None
}

fn wildcard_match(pattern: &str, text: &str) -> bool {
    let (pattern, text) = (pattern.as_bytes(), text.as_bytes());
    let (mut p, mut t, mut star, mut star_text) = (0, 0, None, 0);
    while t < text.len() {
        if p < pattern.len() && (pattern[p] == b'?' || pattern[p] == text[t]) {
            p += 1;
            t += 1;
        } else if p < pattern.len() && pattern[p] == b'*' {
            star = Some(p);
            star_text = t;
            p += 1;
        } else if let Some(mark) = star {
            p = mark + 1;
            star_text += 1;
            t = star_text;
        } else {
            return false;
        }
    }
    while p < pattern.len() && pattern[p] == b'*' {
        p += 1;
    }
    p == pattern.len()
}

fn clean_tracking_url(url: &str) -> Option<String> {
    let mut parsed = Url::parse(url).ok()?;
    parsed.query()?;
    let mut removals: Vec<&str> = Vec::new();
    for rule in query_rules() {
        if !rule.include.iter().any(|pattern| wildcard_match(pattern, url)) {
            continue;
        }
        if rule.exclude.iter().any(|pattern| wildcard_match(pattern, url)) {
            continue;
        }
        removals.extend(rule.params.iter().map(String::as_str));
    }
    if removals.is_empty() {
        return None;
    }
    let pairs: Vec<(String, String)> = parsed.query_pairs().into_owned().collect();
    let before = pairs.len();
    let kept: Vec<(String, String)> = pairs
        .into_iter()
        .filter(|(key, _)| !removals.iter().any(|name| *name == key))
        .collect();
    if kept.len() == before {
        return None;
    }
    if kept.is_empty() {
        parsed.set_query(None);
    } else {
        let mut serializer = parsed.query_pairs_mut();
        serializer.clear();
        serializer.extend_pairs(kept.iter().map(|(key, value)| (key.as_str(), value.as_str())));
    }
    Some(parsed.to_string())
}

fn referrer_origin(referrer: &str) -> Option<String> {
    let parsed = Url::parse(referrer).ok()?;
    if !matches!(parsed.scheme(), "http" | "https") {
        return None;
    }
    let origin = parsed.origin().ascii_serialization();
    if origin == "null" {
        return None;
    }
    Some(format!("{origin}/"))
}

fn engine() -> &'static Engine {
    ENGINE.get_or_init(|| {
        let started = std::time::Instant::now();
        let mut set = FilterSet::new(false);
        let record = set.add_filter_list(FILTERS.to_string(), ParseOptions::default());
        let engine = Engine::new_with_filter_set(set);
        eprintln!(
            "browser shields: loaded filter set {} in {} ms",
            record.source_index,
            started.elapsed().as_millis()
        );
        engine
    })
}

fn request_type(context: COREWEBVIEW2_WEB_RESOURCE_CONTEXT) -> &'static str {
    match context {
        COREWEBVIEW2_WEB_RESOURCE_CONTEXT_DOCUMENT => "document",
        COREWEBVIEW2_WEB_RESOURCE_CONTEXT_STYLESHEET => "stylesheet",
        COREWEBVIEW2_WEB_RESOURCE_CONTEXT_SCRIPT => "script",
        COREWEBVIEW2_WEB_RESOURCE_CONTEXT_IMAGE => "image",
        COREWEBVIEW2_WEB_RESOURCE_CONTEXT_FONT => "font",
        COREWEBVIEW2_WEB_RESOURCE_CONTEXT_XML_HTTP_REQUEST | COREWEBVIEW2_WEB_RESOURCE_CONTEXT_FETCH => {
            "xmlhttprequest"
        }
        COREWEBVIEW2_WEB_RESOURCE_CONTEXT_WEBSOCKET => "websocket",
        COREWEBVIEW2_WEB_RESOURCE_CONTEXT_MEDIA => "media",
        COREWEBVIEW2_WEB_RESOURCE_CONTEXT_PING => "ping",
        _ => "other",
    }
}

fn blocked(url: &str, source: &str, kind: &str, method: &str) -> bool {
    // A brand-new tab's WebView2 source is still about:blank, and after a local
    // file it is a file: URL. Passing either as the initiator makes EasyList/
    // Brave's third-party rules block the next top-level document (seen as a
    // Shields 403 after opening a local file). A document is its own first party.
    let http_source = source.starts_with("http://") || source.starts_with("https://");
    let source = if kind == "document" && (source.is_empty() || !http_source) {
        url
    } else {
        source
    };
    let Ok(request) = Request::new(url, source, kind, method) else {
        return false;
    };
    engine().check_network_request(&request).should_block()
}

/// Attach the Brave Shields network filter to a child browser WebView.
pub fn install(view: &PlatformWebview) -> Result<(), String> {
    let controller = view.controller();
    let webview = unsafe { controller.CoreWebView2() }.map_err(|error| error.to_string())?;
    let environment = view.environment();
    let filter = HSTRING::from("*");
    let context_filter = HSTRING::from("Content-Type: text/plain; charset=utf-8");
    let reason = HSTRING::from("Blocked by V-Agent Brave Shields");
    let response_environment = environment.clone();
    let source_webview = webview.clone();

    unsafe {
        if let Ok(recent) = webview.cast::<ICoreWebView2_13>() {
            if let Ok(profile) = recent.Profile() {
                if let Ok(profile3) = profile.cast::<ICoreWebView2Profile3>() {
                    let _ = profile3.SetPreferredTrackingPreventionLevel(
                        COREWEBVIEW2_TRACKING_PREVENTION_LEVEL_STRICT,
                    );
                }
            }
        }
        webview
            .AddWebResourceRequestedFilter(&filter, COREWEBVIEW2_WEB_RESOURCE_CONTEXT_ALL)
            .map_err(|error| error.to_string())?;
        let handler = WebResourceRequestedEventHandler::create(Box::new(move |_sender, args| {
            let Some(args) = args else { return Ok(()) };
            let request = args.Request()?;
            let mut uri = PWSTR::null();
            request.Uri(&mut uri)?;
            let mut uri = take_pwstr(uri);
            let mut method = PWSTR::null();
            request.Method(&mut method)?;
            let method = take_pwstr(method);
            let mut context = COREWEBVIEW2_WEB_RESOURCE_CONTEXT_OTHER;
            let _ = args.ResourceContext(&mut context);
            let kind = request_type(context);
            // Brave's tracking-parameter clean-up. Changing the WebView2 request
            // here happens before a connection is opened.
            let mut target = uri.clone();
            if kind == "document" {
                for _ in 0..3 {
                    let Some(next) = debounce_destination(&target) else { break };
                    if next == target {
                        break;
                    }
                    target = next;
                }
                if let Some(cleaned) = clean_tracking_url(&target) {
                    target = cleaned;
                }
            }
            if target != uri && request.SetUri(&HSTRING::from(target.as_str())).is_ok() {
                uri = target;
            }
            let mut source = PWSTR::null();
            let _ = source_webview.Source(&mut source);
            let source = take_pwstr(source);
            if let Ok(headers) = request.Headers() {
                let _ = headers.SetHeader(&HSTRING::from("Sec-GPC"), &HSTRING::from("1"));
                let mut referrer = PWSTR::null();
                if headers.GetHeader(&HSTRING::from("Referer"), &mut referrer).is_ok() {
                    let referrer = take_pwstr(referrer);
                    if let Some(origin) = referrer_origin(&referrer) {
                        if origin != referrer {
                            let _ = headers.SetHeader(
                                &HSTRING::from("Referer"),
                                &HSTRING::from(origin),
                            );
                        }
                    }
                }
            }
            if blocked(&uri, &source, kind, &method) {
                let response = response_environment.CreateWebResourceResponse(
                    None,
                    403,
                    &reason,
                    &context_filter,
                )?;
                args.SetResponse(&response)?;
                BLOCKED.fetch_add(1, Ordering::Relaxed);
            }
            Ok(())
        }));
        let mut token = 0i64;
        webview
            .add_WebResourceRequested(&handler, &mut token)
            .map_err(|error| error.to_string())?;
    }
    Ok(())
}

/// Remove the integrated browser's WebView2 history without touching cookies, sessions,
/// cache or the UI's own localStorage.
pub fn start_clear_browsing_history(
    view: &PlatformWebview,
) -> Result<std::sync::mpsc::Receiver<bool>, String> {
    let controller = view.controller();
    let webview = unsafe { controller.CoreWebView2() }.map_err(|error| error.to_string())?;
    let recent = webview
        .cast::<ICoreWebView2_13>()
        .map_err(|error| error.to_string())?;
    let profile = unsafe { recent.Profile() }.map_err(|error| error.to_string())?;
    let profile = profile
        .cast::<ICoreWebView2Profile2>()
        .map_err(|error| error.to_string())?;
    let (sender, receiver) = std::sync::mpsc::sync_channel(1);
    let handler = ClearBrowsingDataCompletedHandler::create(Box::new(move |result| {
        let _ = sender.send(result.is_ok());
        Ok(())
    }));
    unsafe {
        profile.ClearBrowsingData(
            COREWEBVIEW2_BROWSING_DATA_KINDS_BROWSING_HISTORY,
            &handler,
        )
    }
    .map_err(|error| error.to_string())?;
    Ok(receiver)
}

/// Page script for this URL: Brave query-parameter cleanup plus the cosmetic
/// CSS/scriptlets that adblock-rust selects for it.
pub fn page_script(url: &str) -> Option<String> {
    if !(url.starts_with("http://") || url.starts_with("https://")) {
        return None;
    }
    let mut visible = url.to_string();
    for _ in 0..3 {
        let Some(next) = debounce_destination(&visible) else { break };
        if next == visible {
            break;
        }
        visible = next;
    }
    if let Some(cleaned) = clean_tracking_url(&visible) {
        visible = cleaned;
    }
    let resources = engine().url_cosmetic_resources(&visible);
    let mut parts = Vec::new();
    if visible != url {
        if let Ok(cleaned) = serde_json::to_string(&visible) {
            parts.push(format!(
                "try{{if(location.href!=={cleaned})history.replaceState(history.state,'',{cleaned});}}catch(e){{}}"
            ));
        }
    }
    if !resources.hide_selectors.is_empty() {
        let selectors: Vec<&str> = resources.hide_selectors.iter().map(String::as_str).collect();
        let css = selectors.join(",\n") + "{display:none!important}";
        if let Ok(css) = serde_json::to_string(&css) {
            parts.push(format!(
                "(()=>{{const s=document.getElementById('val-brave-shields');\
                 if(s)return;const e=document.createElement('style');\
                 e.id='val-brave-shields';e.textContent={css};document.documentElement.appendChild(e);}})();"
            ));
        }
    }
    if !resources.injected_script.is_empty() {
        parts.push(resources.injected_script);
    }
    if parts.is_empty() {
        None
    } else {
        Some(parts.join("\n"))
    }
}

/// Number of requests rejected since launch (diagnostics only).
pub fn blocked_count() -> u64 {
    BLOCKED.load(Ordering::Relaxed)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn wildcard_filter_patterns_match_urls() {
        assert!(wildcard_match("*://*/*", "https://example.com/a"));
        assert!(wildcard_match("*://*.facebook.com/*", "https://www.facebook.com/x"));
        assert!(!wildcard_match("*://*.facebook.com/*", "https://example.com/x"));
        assert!(wildcard_match("https://buy.geni.us/Proxy.ashx?*", "https://buy.geni.us/Proxy.ashx?url=x"));
    }

    #[test]
    fn brave_query_rules_strip_tracking_parameters() {
        assert_eq!(
            clean_tracking_url("https://example.com/search?q=cats&utm_source=news&fbclid=abc"),
            Some("https://example.com/search?q=cats".to_string())
        );
        assert_eq!(clean_tracking_url("https://example.com/search?q=cats"), None);
        assert_eq!(clean_tracking_url("http://127.0.0.1:8787/?q=hello&utm_source=spam&fbclid=abc"), Some("http://127.0.0.1:8787/?q=hello".to_string()));
    }

    #[test]
    fn cold_start_document_is_first_party_but_ads_are_still_blocked() {
        assert!(!blocked("http://127.0.0.1:8787/", "about:blank", "document", "GET"));
        assert!(!blocked("https://example.com/", "about:blank", "document", "GET"));
        assert!(!blocked("http://127.0.0.1:8788/check", "file:///D:/tmp/page.html", "document", "GET"));
        assert!(blocked(
            "https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js",
            "https://example.com/",
            "script",
            "GET"
        ));
    }

    #[test]
    fn brave_debounce_skips_link_trackers() {
        assert_eq!(
            debounce_destination("https://r.bttn.io/x?btn_url=https%3A%2F%2Fexample.com%2Fpath%3Futm_source%3Dmail"),
            Some("https://example.com/path?utm_source=mail".to_string())
        );
        assert_eq!(debounce_destination("https://example.com/?btn_url=https%3A%2F%2Fexample.org%2F"), None);
    }

}
