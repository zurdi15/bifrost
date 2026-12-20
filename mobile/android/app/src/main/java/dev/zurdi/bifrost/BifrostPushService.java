package dev.zurdi.bifrost;

import android.content.Context;
import android.content.SharedPreferences;
import android.net.Uri;
import android.util.Log;

import androidx.annotation.NonNull;

import org.json.JSONArray;
import org.json.JSONObject;
import org.unifiedpush.android.connector.FailedReason;
import org.unifiedpush.android.connector.PushService;
import org.unifiedpush.android.connector.data.PublicKeySet;
import org.unifiedpush.android.connector.data.PushEndpoint;
import org.unifiedpush.android.connector.data.PushMessage;

import java.nio.charset.StandardCharsets;

/**
 * UnifiedPush events from the distributor. The connector holds the Web Push keys and
 * decrypts; this turns payloads into notifications and endpoints into hub registrations.
 */
public class BifrostPushService extends PushService {
    private static final String TAG = "BifrostPush";
    static final String PREFS = "bf_push";

    static SharedPreferences prefs(Context context) {
        return context.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    @Override
    public void onNewEndpoint(@NonNull PushEndpoint endpoint, @NonNull String instance) {
        PublicKeySet keys = endpoint.getPubKeySet();
        if (keys == null) {
            BifrostNativePlugin.emitFailure("INTERNAL_ERROR");
            return;
        }
        prefs(this).edit().putString("endpoint", endpoint.getUrl()).apply();
        if (!BifrostNativePlugin.emitEndpoint(endpoint.getUrl(), keys.getPubKey(), keys.getAuth())) {
            EndpointSync.enqueue(this, endpoint.getUrl(), keys.getPubKey(), keys.getAuth());
        }
    }

    @Override
    public void onMessage(@NonNull PushMessage message, @NonNull String instance) {
        if (!message.getDecrypted()) {
            Log.w(TAG, "dropped a message the connector could not decrypt");
            return;
        }
        JSONObject payload;
        try {
            payload = new JSONObject(new String(message.getContent(), StandardCharsets.UTF_8));
        } catch (Exception e) {
            Log.w(TAG, "dropped a message that is not JSON");
            return;
        }
        String type = payload.optString("type");
        if ("dismiss".equals(type)) {
            JSONArray ids = payload.optJSONArray("ids");
            if (ids != null) Notifier.cancel(this, ids);
        } else if ("notification".equals(type) || "test".equals(type)) {
            Notifier.show(this, payload);
        } else {
            return;
        }
        if (!BifrostNativePlugin.emitPayload(payload)) Received.add(this, payload);
    }

    @Override
    public void onRegistrationFailed(@NonNull FailedReason reason, @NonNull String instance) {
        BifrostNativePlugin.emitFailure(reason.name());
    }

    @Override
    public void onUnregistered(@NonNull String instance) {
        prefs(this).edit().remove("endpoint").apply();
        BifrostNativePlugin.emitUnregistered();
    }

    static String endpointHost(Context context) {
        String url = prefs(context).getString("endpoint", null);
        return url == null ? null : Uri.parse(url).getHost();
    }
}
