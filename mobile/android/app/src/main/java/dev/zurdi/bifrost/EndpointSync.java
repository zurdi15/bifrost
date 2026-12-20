package dev.zurdi.bifrost;

import android.content.Context;

import androidx.annotation.NonNull;
import androidx.work.Constraints;
import androidx.work.Data;
import androidx.work.ExistingWorkPolicy;
import androidx.work.NetworkType;
import androidx.work.OneTimeWorkRequest;
import androidx.work.WorkManager;
import androidx.work.Worker;
import androidx.work.WorkerParameters;

import org.json.JSONObject;

import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;

/**
 * A new push endpoint while the app is closed: tell the hub ourselves, or push would break
 * silently until the next start. Reads the hub and token from the vault (the app's session).
 */
public final class EndpointSync extends Worker {
    private static final String WORK = "bifrost-endpoint-sync";

    public EndpointSync(@NonNull Context context, @NonNull WorkerParameters params) {
        super(context, params);
    }

    static void enqueue(Context context, String url, String p256dh, String auth) {
        Data data = new Data.Builder().putString("url", url).putString("p256dh", p256dh).putString("auth", auth).build();
        OneTimeWorkRequest request = new OneTimeWorkRequest.Builder(EndpointSync.class)
                .setInputData(data)
                .setConstraints(new Constraints.Builder().setRequiredNetworkType(NetworkType.CONNECTED).build())
                .build();
        WorkManager.getInstance(context).enqueueUniqueWork(WORK, ExistingWorkPolicy.REPLACE, request);
    }

    @NonNull
    @Override
    public Result doWork() {
        String session = Vault.get(getApplicationContext(), "session");
        if (session == null) return Result.failure();
        HttpURLConnection connection = null;
        try {
            JSONObject saved = new JSONObject(session);
            String hub = saved.optString("hubUrl", "");
            String token = saved.optString("token", "");
            if (hub.isEmpty() || token.isEmpty() || "null".equals(token)) return Result.failure();
            JSONObject body = new JSONObject()
                    .put("endpoint", getInputData().getString("url"))
                    .put("p256dh", getInputData().getString("p256dh"))
                    .put("auth", getInputData().getString("auth"));
            connection = (HttpURLConnection) new URL(hub + "/api/v1/devices/me/push").openConnection();
            connection.setRequestMethod("PUT");
            connection.setConnectTimeout(15_000);
            connection.setReadTimeout(15_000);
            connection.setDoOutput(true);
            connection.setRequestProperty("Content-Type", "application/json");
            connection.setRequestProperty("Authorization", "Bearer " + token);
            try (OutputStream out = connection.getOutputStream()) {
                out.write(body.toString().getBytes(StandardCharsets.UTF_8));
            }
            int status = connection.getResponseCode();
            if (status >= 200 && status < 300) return Result.success();
            // 4xx: the token is gone or the hub refuses it; retrying will not change that.
            return status >= 500 ? Result.retry() : Result.failure();
        } catch (Exception e) {
            // Off the hub's network (no VPN): try again later.
            return Result.retry();
        } finally {
            if (connection != null) connection.disconnect();
        }
    }
}
