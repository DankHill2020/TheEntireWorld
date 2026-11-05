package com.theentireworld.techconnector;

import android.Manifest;
import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.net.Uri;
import android.os.Bundle;
import android.webkit.PermissionRequest;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Toast;

import java.util.Locale;

public final class MainActivity extends Activity {
    private static final int CAMERA_PERMISSION_REQUEST = 41;
    private static final int FILE_CHOOSER_REQUEST = 42;
    private static final String RELAY_HOST = "relay.theentireworld.net";
    private static final String SITE_HOST = "theentireworld.net";
    private static final String SITE_WWW_HOST = "www.theentireworld.net";

    private WebView webView;
    private PermissionRequest pendingWebPermission;
    private ValueCallback<Uri[]> pendingFileChooser;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        getWindow().setStatusBarColor(Color.rgb(7, 8, 13));
        getWindow().setNavigationBarColor(Color.rgb(7, 8, 13));

        webView = new WebView(this);
        webView.setBackgroundColor(Color.rgb(7, 8, 13));
        configureWebView(webView);
        setContentView(webView);

        if (savedInstanceState != null) {
            webView.restoreState(savedInstanceState);
        } else {
            webView.loadUrl(startUrl(getIntent()));
        }
    }

    private void configureWebView(WebView view) {
        WebSettings settings = view.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setDatabaseEnabled(true);
        settings.setMediaPlaybackRequiresUserGesture(false);
        settings.setBuiltInZoomControls(true);
        settings.setDisplayZoomControls(false);
        settings.setSupportZoom(true);
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_ALWAYS_ALLOW);
        settings.setUserAgentString(settings.getUserAgentString() + " TechConnectorAndroid/1.1.2");

        WebView.setWebContentsDebuggingEnabled(BuildConfig.DEBUG);
        view.setWebViewClient(new SafeNavigationClient());
        view.setWebChromeClient(new MobileChromeClient());
    }

    private String startUrl(Intent intent) {
        Uri incoming = intent == null ? null : intent.getData();
        return incoming != null && isAllowedUri(incoming) ? incoming.toString() : BuildConfig.MOBILE_URL;
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        webView.loadUrl(startUrl(intent));
    }

    @Override
    protected void onSaveInstanceState(Bundle outState) {
        webView.saveState(outState);
        super.onSaveInstanceState(outState);
    }

    @Override
    public void onBackPressed() {
        if (webView.canGoBack()) {
            webView.goBack();
        } else {
            super.onBackPressed();
        }
    }

    @Override
    protected void onDestroy() {
        if (webView != null) {
            webView.stopLoading();
            webView.setWebChromeClient(null);
            webView.setWebViewClient(null);
            webView.destroy();
        }
        super.onDestroy();
    }

    private boolean isAllowedUri(Uri uri) {
        String scheme = lower(uri.getScheme());
        String host = lower(uri.getHost());
        if ("https".equals(scheme)
                && (RELAY_HOST.equals(host) || SITE_HOST.equals(host) || SITE_WWW_HOST.equals(host))) {
            return true;
        }
        return "http".equals(scheme) && isPrivateLanHost(host);
    }

    private boolean isPrivateLanHost(String host) {
        if (host.isEmpty() || "localhost".equals(host) || host.endsWith(".local")) {
            return true;
        }
        if (host.startsWith("10.") || host.startsWith("192.168.") || host.startsWith("127.")) {
            return true;
        }
        if (host.startsWith("172.")) {
            String[] pieces = host.split("\\.");
            if (pieces.length == 4) {
                try {
                    int second = Integer.parseInt(pieces[1]);
                    return second >= 16 && second <= 31;
                } catch (NumberFormatException ignored) {
                    return false;
                }
            }
        }
        return "::1".equals(host) || host.startsWith("fc") || host.startsWith("fd");
    }

    private static String lower(String value) {
        return value == null ? "" : value.toLowerCase(Locale.ROOT);
    }

    private void openExternal(Uri uri) {
        try {
            startActivity(new Intent(Intent.ACTION_VIEW, uri));
        } catch (ActivityNotFoundException exception) {
            Toast.makeText(this, "No app can open this link.", Toast.LENGTH_SHORT).show();
        }
    }

    private final class SafeNavigationClient extends WebViewClient {
        @Override
        public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
            if (request.isForMainFrame()) {
                showConnectionError(view);
            }
        }

        @Override
        public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
            Uri uri = request.getUrl();
            if (isAllowedUri(uri)) {
                return false;
            }
            openExternal(uri);
            return true;
        }
    }

    private void showConnectionError(WebView view) {
        String html = "<!doctype html><meta name='viewport' content='width=device-width,initial-scale=1'>"
                + "<style>body{margin:0;background:#07080d;color:#f5f7ff;font-family:sans-serif;display:grid;"
                + "min-height:100vh;place-items:center}.card{max-width:420px;margin:24px;padding:28px;"
                + "border:1px solid #33415a;border-radius:22px;background:#101622;text-align:center}"
                + "h1{font-size:24px}p{color:#aeb8cc;line-height:1.5}button{border:0;border-radius:12px;"
                + "padding:14px 20px;background:#5b8cff;color:white;font-weight:700}</style>"
                + "<div class='card'><h1>Tech Connector is offline</h1>"
                + "<p>The mobile service could not be reached. Check your internet connection and try again.</p>"
                + "<button onclick=\"location.replace('" + BuildConfig.MOBILE_URL + "')\">Try again</button></div>";
        view.loadDataWithBaseURL(BuildConfig.MOBILE_URL, html, "text/html", "UTF-8", null);
    }

    private final class MobileChromeClient extends WebChromeClient {
        @Override
        public void onPermissionRequest(PermissionRequest request) {
            runOnUiThread(() -> {
                boolean asksForCamera = false;
                for (String resource : request.getResources()) {
                    if (PermissionRequest.RESOURCE_VIDEO_CAPTURE.equals(resource)) {
                        asksForCamera = true;
                        break;
                    }
                }
                Uri origin = request.getOrigin();
                if (!asksForCamera || origin == null || !isAllowedUri(origin)) {
                    request.deny();
                    return;
                }
                if (checkSelfPermission(Manifest.permission.CAMERA) == PackageManager.PERMISSION_GRANTED) {
                    request.grant(new String[]{PermissionRequest.RESOURCE_VIDEO_CAPTURE});
                    return;
                }
                pendingWebPermission = request;
                requestPermissions(new String[]{Manifest.permission.CAMERA}, CAMERA_PERMISSION_REQUEST);
            });
        }

        @Override
        public boolean onShowFileChooser(
                WebView view,
                ValueCallback<Uri[]> filePathCallback,
                FileChooserParams fileChooserParams
        ) {
            if (pendingFileChooser != null) {
                pendingFileChooser.onReceiveValue(null);
            }
            pendingFileChooser = filePathCallback;
            try {
                startActivityForResult(fileChooserParams.createIntent(), FILE_CHOOSER_REQUEST);
                return true;
            } catch (ActivityNotFoundException exception) {
                pendingFileChooser = null;
                Toast.makeText(MainActivity.this, "No file picker is available.", Toast.LENGTH_SHORT).show();
                return false;
            }
        }
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] grantResults) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults);
        if (requestCode != CAMERA_PERMISSION_REQUEST || pendingWebPermission == null) {
            return;
        }
        if (grantResults.length > 0 && grantResults[0] == PackageManager.PERMISSION_GRANTED) {
            pendingWebPermission.grant(new String[]{PermissionRequest.RESOURCE_VIDEO_CAPTURE});
        } else {
            pendingWebPermission.deny();
            Toast.makeText(this, "Camera access is needed to scan pairing codes.", Toast.LENGTH_LONG).show();
        }
        pendingWebPermission = null;
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode == FILE_CHOOSER_REQUEST && pendingFileChooser != null) {
            pendingFileChooser.onReceiveValue(
                    WebChromeClient.FileChooserParams.parseResult(resultCode, data)
            );
            pendingFileChooser = null;
        }
    }
}
