package pl.maciej.jarvispanel;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/**
 * Weryfikator mówcy „Hey Jarvis” wyuczony na malince (glos_nauka.py) — odpowiednik custom verifier z openWakeWord:
 * StandardScaler + regresja logistyczna na cechach, które i tak liczymy (16 embeddingów × 96 = wejście hey_jarvis).
 * Skalowanie wliczamy w wagi przy wczytaniu, więc jedno sprawdzenie to 1536 mnożeń.
 */
final class Weryfikator {
    final long wersja;
    final float prog;           // próg zalecany przez trening (środek między Twoim głosem a inną mową)
    final int nPoz;
    final int nNeg;
    final int nFalszywe;
    private final float[] w;
    private final double b;

    private Weryfikator(long wersja, float prog, int nPoz, int nNeg, int nFalszywe, float[] w, double b) {
        this.wersja = wersja;
        this.prog = prog;
        this.nPoz = nPoz;
        this.nNeg = nNeg;
        this.nFalszywe = nFalszywe;
        this.w = w;
        this.b = b;
    }

    static Weryfikator zJson(JSONObject m, int dim) throws JSONException {
        JSONArray mean = m.getJSONArray("mean");
        JSONArray scale = m.getJSONArray("scale");
        JSONArray coef = m.getJSONArray("coef");
        if (mean.length() != dim || scale.length() != dim || coef.length() != dim) {
            throw new JSONException("model głosu: zły rozmiar (" + coef.length() + " zamiast " + dim + ")");
        }
        float[] w = new float[dim];
        double b = m.getDouble("intercept");
        for (int i = 0; i < dim; i++) {
            double s = scale.getDouble(i);
            double wi = coef.getDouble(i) / (s == 0 ? 1 : s);
            w[i] = (float) wi;
            b -= mean.getDouble(i) * wi;
        }
        return new Weryfikator(m.getLong("wersja"), (float) m.optDouble("prog", 0.5), m.optInt("n_poz"),
                m.optInt("n_neg"), m.optInt("n_falszywe"), w, b);
    }

    /** Prawdopodobieństwo 0..1, że to „Hey Jarvis” powiedziane Twoim głosem. */
    float p(float[] cechy) {
        double z = b;
        for (int i = 0; i < w.length; i++) z += cechy[i] * w[i];
        return (float) (1.0 / (1.0 + Math.exp(-Math.max(-40, Math.min(40, z)))));
    }
}
