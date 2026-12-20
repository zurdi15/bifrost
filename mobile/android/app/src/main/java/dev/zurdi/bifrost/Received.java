package dev.zurdi.bifrost;

import android.content.Context;
import android.content.SharedPreferences;

import org.json.JSONArray;
import org.json.JSONException;
import org.json.JSONObject;

/** Payloads that arrived while the WebView was not running, for drainReceived (at most 200). */
final class Received {
    private static final String PREFS = "bf_received";
    private static final String KEY = "items";
    private static final int CAP = 200;

    private Received() {}

    private static SharedPreferences prefs(Context context) {
        return context.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    static synchronized void add(Context context, JSONObject payload) {
        JSONArray items = read(context);
        items.put(payload);
        JSONArray kept = new JSONArray();
        for (int i = Math.max(0, items.length() - CAP); i < items.length(); i++) kept.put(items.opt(i));
        prefs(context).edit().putString(KEY, kept.toString()).apply();
    }

    static synchronized JSONArray drain(Context context) {
        JSONArray items = read(context);
        prefs(context).edit().remove(KEY).apply();
        return items;
    }

    private static JSONArray read(Context context) {
        try {
            return new JSONArray(prefs(context).getString(KEY, "[]"));
        } catch (JSONException e) {
            return new JSONArray();
        }
    }
}
