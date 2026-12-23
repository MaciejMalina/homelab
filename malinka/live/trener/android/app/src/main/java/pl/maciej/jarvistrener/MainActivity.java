package pl.maciej.jarvistrener;

import android.annotation.SuppressLint;
import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.content.SharedPreferences;
import android.graphics.Color;
import android.net.Uri;
import android.os.Bundle;
import android.text.InputType;
import android.text.TextUtils;
import android.view.KeyEvent;
import android.view.View;
import android.view.WindowManager;
import android.webkit.JavascriptInterface;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.TextView;

import java.net.MalformedURLException;
import java.net.URL;

/**
 * JARVIS Trener: pełnoekranowy WebView z appką z malinki (tylko przez Tailscale).
 * Appka aktualizuje się sama przy każdym wdrożeniu na malince — APK trzeba zmieniać tylko przy zmianie tej nakładki.
 * Adres użytkownik wpisuje raz przy pierwszym uruchomieniu (zapisany w SharedPreferences).
 * Most JS "TrenerApp": ekran nie gaśnie w trakcie treningu (Wake Lock API w WebView nie działa).
 */
public class MainActivity extends Activity {
    private static final String PREF_NAZWA = "trener";
    private static final String PREF_URL = "url";
    private static final String STAN_DIALOG = "dialog_otwarty";
    private static final String STAN_DIALOG_ANULUJ = "dialog_anuluj";
    private static final String STAN_DIALOG_TEKST = "dialog_tekst";
    private static final String STAN_DIALOG_BLAD = "dialog_blad";

    private SharedPreferences prefs;
    private AlertDialog dialogAdresu;
    private EditText poleAdresu;
    private TextView poleBledu;
    private boolean dialogMoznaAnulowac;

    WebView web;

    @SuppressLint({"SetJavaScriptEnabled", "AddJavascriptInterface"})
    @Override
    protected void onCreate(Bundle b) {
        super.onCreate(b);
        prefs = getSharedPreferences(PREF_NAZWA, MODE_PRIVATE);

        web = new WebView(this);
        web.setBackgroundColor(Color.parseColor("#0d0f12"));
        setContentView(web);

        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        // sygnał końca przerwy (AudioContext) bez dotknięcia w tej samej chwili
        s.setMediaPlaybackRequiresUserGesture(false);
        s.setUserAgentString(s.getUserAgentString() + " JarvisTrener/1");

        web.addJavascriptInterface(new Bridge(), "TrenerApp");
        web.setWebChromeClient(new WebChromeClient());
        web.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest r) {
                Uri u = r.getUrl();
                String host = zapisanyHost();
                if (host != null && host.equalsIgnoreCase(u.getHost())) return false;
                // linki na zewnątrz (np. zdjęcia ćwiczeń, intervals.icu) — w przeglądarce
                try {
                    startActivity(new Intent(Intent.ACTION_VIEW, u));
                } catch (Exception ignored) {
                }
                return true;
            }

            @Override
            public void onReceivedError(WebView v, WebResourceRequest r, WebResourceError e) {
                if (r.isForMainFrame()) showOffline(String.valueOf(e.getDescription()));
            }
        });

        String url = zapisanyUrl();
        if (url.isEmpty()) {
            String wstepny = b != null ? b.getString(STAN_DIALOG_TEKST, "") : "";
            String blad = b != null ? b.getString(STAN_DIALOG_BLAD, null) : null;
            pokazDialogAdresu(false, wstepny, blad);
        } else {
            if (b != null) web.restoreState(b);
            else web.loadUrl(url);
            if (b != null && b.getBoolean(STAN_DIALOG, false)) {
                pokazDialogAdresu(
                        b.getBoolean(STAN_DIALOG_ANULUJ, true),
                        b.getString(STAN_DIALOG_TEKST, url),
                        b.getString(STAN_DIALOG_BLAD, null));
            }
        }
    }

    private String zapisanyUrl() {
        String u = prefs.getString(PREF_URL, "");
        return u == null ? "" : u.trim();
    }

    private String zapisanyHost() {
        String u = zapisanyUrl();
        if (u.isEmpty()) return null;
        String h = Uri.parse(u).getHost();
        return (h == null || h.isEmpty()) ? null : h;
    }

    /**
     * Przyjmuje pełny URL HTTPS (np. https://nazwa.tailnet.ts.net:8444/) albo samą nazwę hosta
     * (dopisuje https:// i domyślny port :8444). Wymaga schematu https i niepustego hosta.
     */
    static String normalizujUrl(String raw) {
        if (raw == null) return null;
        String s = raw.trim();
        if (s.isEmpty() || s.matches(".*\\s+.*")) return null;
        boolean bezSchematu = !s.contains("://");
        if (bezSchematu) s = "https://" + s;
        final URL parsed;
        try {
            parsed = new URL(s);
        } catch (MalformedURLException e) {
            return null;
        }
        if (!"https".equalsIgnoreCase(parsed.getProtocol())) return null;
        String host = parsed.getHost();
        if (host == null || host.isEmpty()) return null;
        int port = parsed.getPort();
        if (bezSchematu && port == -1) port = 8444;
        String path = parsed.getPath();
        if (path == null || path.isEmpty()) path = "/";
        StringBuilder out = new StringBuilder("https://").append(host);
        if (port != -1) out.append(':').append(port);
        out.append(path);
        if (parsed.getQuery() != null) out.append('?').append(parsed.getQuery());
        return out.toString();
    }

    private void pokazDialogAdresu(boolean moznaAnulowac, String tekstPoczatkowy, String blad) {
        if (dialogAdresu != null && dialogAdresu.isShowing()) return;
        int pad = (int) (16 * getResources().getDisplayMetrics().density);
        LinearLayout box = new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        box.setPadding(pad, pad, pad, 0);

        TextView opis = new TextView(this);
        opis.setText("Wpisz pełny adres HTTPS albo samą nazwę hosta Tailscale (domyślny port 8444):");

        EditText pole = new EditText(this);
        pole.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        pole.setSingleLine(true);
        pole.setHint("https://nazwa.tailnet.ts.net:8444/");
        if (tekstPoczatkowy != null && !tekstPoczatkowy.isEmpty()) {
            pole.setText(tekstPoczatkowy);
            pole.setSelection(tekstPoczatkowy.length());
        }

        TextView err = new TextView(this);
        err.setTextColor(Color.parseColor("#ff6b6b"));
        err.setPadding(0, pad / 2, 0, 0);
        if (blad != null && !blad.isEmpty()) {
            err.setText(blad);
            err.setVisibility(View.VISIBLE);
        } else {
            err.setVisibility(View.GONE);
        }

        box.addView(opis);
        box.addView(pole);
        box.addView(err);

        AlertDialog.Builder ab = new AlertDialog.Builder(this)
                .setTitle("Adres aplikacji Trener")
                .setView(box)
                .setCancelable(moznaAnulowac)
                .setPositiveButton("Zapisz", null);
        if (moznaAnulowac) ab.setNegativeButton("Anuluj", null);

        AlertDialog d = ab.create();
        d.setOnShowListener(x -> d.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener(v -> {
            String wynik = normalizujUrl(pole.getText().toString());
            if (wynik == null) {
                err.setText("Podaj poprawny adres HTTPS lub nazwę hosta (np. nazwa.tailnet.ts.net).");
                err.setVisibility(View.VISIBLE);
                return;
            }
            prefs.edit().putString(PREF_URL, wynik).apply();
            d.dismiss();
            web.loadUrl(wynik);
        }));
        d.setOnDismissListener(x -> {
            if (dialogAdresu == d) {
                dialogAdresu = null;
                poleAdresu = null;
                poleBledu = null;
            }
        });

        dialogAdresu = d;
        poleAdresu = pole;
        poleBledu = err;
        dialogMoznaAnulowac = moznaAnulowac;
        d.show();
    }

    void showOffline(String why) {
        String adres = zapisanyUrl();
        String html = "<html><head><meta name=viewport content='width=device-width,initial-scale=1'>"
                + "<style>body{background:#0d0f12;color:#e8ecf0;font:16px system-ui;display:flex;flex-direction:column;"
                + "align-items:center;justify-content:center;height:100vh;margin:0;padding:24px;box-sizing:border-box;text-align:center}"
                + "b{font-size:22px}p{color:#8b95a1}button{font:inherit;font-weight:700;background:#c6f432;color:#10130a;"
                + "border:0;border-radius:14px;padding:14px 28px;margin-top:12px}"
                + "button.alt{background:transparent;color:#8b95a1;border:1px solid #2b313a;font-weight:500}</style></head><body>"
                + "<b>Brak połączenia z malinką</b>"
                + "<p>Sprawdź, czy Tailscale na telefonie jest włączony i czy jest internet.</p>"
                + (adres.isEmpty() ? "" : "<p style='font-size:12px'>" + TextUtils.htmlEncode(adres) + "</p>")
                + "<p style='font-size:12px'>" + TextUtils.htmlEncode(why) + "</p>"
                + "<button onclick='TrenerApp.reload()'>Spróbuj ponownie</button>"
                + "<button class='alt' onclick='TrenerApp.changeUrl()'>Zmień adres</button></body></html>";
        web.loadDataWithBaseURL(null, html, "text/html", "utf-8", null);
    }

    class Bridge {
        @JavascriptInterface
        public void keepScreenOn(boolean on) {
            runOnUiThread(() -> {
                if (on) getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
                else getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON);
            });
        }

        @JavascriptInterface
        public void reload() {
            runOnUiThread(() -> {
                String u = zapisanyUrl();
                if (u.isEmpty()) pokazDialogAdresu(false, "", null);
                else web.loadUrl(u);
            });
        }

        @JavascriptInterface
        public void changeUrl() {
            runOnUiThread(() -> {
                String u = zapisanyUrl();
                pokazDialogAdresu(!u.isEmpty(), u, null);
            });
        }
    }

    @Override
    public boolean onKeyDown(int code, KeyEvent e) {
        if (code == KeyEvent.KEYCODE_BACK && web.canGoBack()) {
            web.goBack();
            return true;
        }
        return super.onKeyDown(code, e);
    }

    @Override
    protected void onSaveInstanceState(Bundle out) {
        super.onSaveInstanceState(out);
        if (!zapisanyUrl().isEmpty()) web.saveState(out);
        if (dialogAdresu != null && dialogAdresu.isShowing()) {
            out.putBoolean(STAN_DIALOG, true);
            out.putBoolean(STAN_DIALOG_ANULUJ, dialogMoznaAnulowac);
            if (poleAdresu != null) out.putString(STAN_DIALOG_TEKST, poleAdresu.getText().toString());
            if (poleBledu != null && poleBledu.getVisibility() == View.VISIBLE) {
                out.putString(STAN_DIALOG_BLAD, poleBledu.getText().toString());
            }
        }
    }

    @Override
    protected void onResume() {
        super.onResume();
        web.onResume();
    }

    @Override
    protected void onPause() {
        super.onPause();
        web.onPause();
    }

    @Override
    protected void onDestroy() {
        if (dialogAdresu != null && dialogAdresu.isShowing()) dialogAdresu.dismiss();
        dialogAdresu = null;
        poleAdresu = null;
        poleBledu = null;
        super.onDestroy();
    }
}
