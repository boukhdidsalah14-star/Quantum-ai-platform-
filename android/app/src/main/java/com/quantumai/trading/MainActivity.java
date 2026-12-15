package com.quantumai.trading;

import android.app.Activity;
import android.app.AlertDialog;
import android.os.Bundle;
import android.os.Build;
import android.os.Handler;
import android.os.Looper;
import android.webkit.CookieManager;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.content.Intent;
import android.net.Uri;
import android.provider.Settings;
import android.Manifest;
import android.content.pm.PackageManager;
import android.widget.Toast;

public class MainActivity extends Activity {
    private static final String HOME = "https://quantum-ai-iqoption-preview.onrender.com/";
    private static final int OVERLAY_PERMISSION_REQUEST = 7104;
    private static final int NOTIFICATION_PERMISSION_REQUEST = 7105;
    private WebView webView;
    private boolean askedOverlay = false;
    private boolean serviceStartRequested = false;
    private final Handler cookieHandler = new Handler(Looper.getMainLooper());
    private final Runnable cookieSync = new Runnable() {
        @Override public void run() {
            syncAssistantSession();
            if (!isFinishing()) cookieHandler.postDelayed(this, 2500);
        }
    };

    @Override protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        getWindow().setStatusBarColor(android.graphics.Color.rgb(2, 9, 22));
        getWindow().setNavigationBarColor(android.graphics.Color.rgb(2, 9, 22));
        webView = new WebView(this);
        setContentView(webView);
        WebSettings settings = webView.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(true);
        settings.setDatabaseEnabled(true);
        settings.setLoadsImagesAutomatically(true);
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        CookieManager cookies = CookieManager.getInstance();
        cookies.setAcceptCookie(true);
        cookies.setAcceptThirdPartyCookies(webView, false);
        webView.setWebChromeClient(new WebChromeClient());
        webView.setWebViewClient(new WebViewClient() {
            @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                Uri uri = request.getUrl();
                String host = uri.getHost() == null ? "" : uri.getHost().toLowerCase();
                if (host.equals("quantum-ai-iqoption-preview.onrender.com")) return false;
                try { startActivity(new Intent(Intent.ACTION_VIEW, uri)); } catch (Exception ignored) {}
                return true;
            }
        });
        if (savedInstanceState == null) webView.loadUrl(HOME);
        else webView.restoreState(savedInstanceState);

        if (Build.VERSION.SDK_INT >= 33
                && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
            requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, NOTIFICATION_PERMISSION_REQUEST);
        }
    }

    @Override protected void onResume() {
        super.onResume();
        cookieHandler.removeCallbacks(cookieSync);
        cookieHandler.post(cookieSync);
        if (Build.VERSION.SDK_INT >= 23 && Settings.canDrawOverlays(this)) startFloatingAssistant();
        if (!askedOverlay && Build.VERSION.SDK_INT >= 23 && !Settings.canDrawOverlays(this)) {
            askedOverlay = true;
            new AlertDialog.Builder(this)
                .setTitle("Enable QUANTUM AI floating assistant?")
                .setMessage("Allow display over other apps to use the movable signal circle over Pocket Option or Chrome. No trades are placed by this assistant. You can choose NOT NOW and enable it later.")
                .setPositiveButton("ENABLE", (dialog, which) -> {
                    Intent intent = new Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION,
                            Uri.parse("package:" + getPackageName()));
                    startActivityForResult(intent, OVERLAY_PERMISSION_REQUEST);
                })
                .setNegativeButton("NOT NOW", (dialog, which) -> {}).show();
        }
    }

    private void syncAssistantSession() {
        String cookie = CookieManager.getInstance().getCookie(HOME);
        Intent service = new Intent(this, FloatingAssistantService.class);
        if (cookie != null) service.putExtra("quantum_session_cookie", cookie);
        try {
            if (Build.VERSION.SDK_INT >= 26) startForegroundService(service); else startService(service);
        } catch (Exception ignored) {}
    }

    @Override protected void onPause() {
        cookieHandler.removeCallbacks(cookieSync);
        super.onPause();
    }

    @Override protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        super.onActivityResult(requestCode, resultCode, data);
        if (requestCode == OVERLAY_PERMISSION_REQUEST) {
            if (Build.VERSION.SDK_INT < 23 || Settings.canDrawOverlays(this)) startFloatingAssistant();
            else Toast.makeText(this, "Overlay permission was not granted. QUANTUM AI still works normally.", Toast.LENGTH_LONG).show();
        }
    }

    private void startFloatingAssistant() {
        if (Build.VERSION.SDK_INT >= 23 && !Settings.canDrawOverlays(this)) return;
        syncAssistantSession();
        serviceStartRequested = true;
        getSharedPreferences("quantum_assistant", MODE_PRIVATE).edit().putBoolean("enabled", true).apply();
    }

    @Override protected void onSaveInstanceState(Bundle outState) {
        super.onSaveInstanceState(outState);
        if (webView != null) webView.saveState(outState);
    }

    @Override public void onBackPressed() {
        if (webView != null && webView.canGoBack()) webView.goBack();
        else super.onBackPressed();
    }

    @Override protected void onDestroy() {
        cookieHandler.removeCallbacks(cookieSync);
        if (webView != null) { webView.destroy(); webView = null; }
        super.onDestroy();
    }
}
