package dev.zurdi.bifrost;

import android.Manifest;
import android.content.Context;
import android.content.pm.ApplicationInfo;
import android.content.pm.PackageManager;
import android.os.Build;

import androidx.biometric.BiometricManager;
import androidx.biometric.BiometricPrompt;
import androidx.core.app.NotificationManagerCompat;
import androidx.core.content.ContextCompat;

import com.getcapacitor.JSArray;
import com.getcapacitor.JSObject;
import com.getcapacitor.PermissionState;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;
import com.getcapacitor.annotation.Permission;
import com.getcapacitor.annotation.PermissionCallback;

import org.json.JSONArray;
import org.json.JSONObject;
import org.unifiedpush.android.connector.UnifiedPush;

import java.util.List;
import java.util.Locale;

/** The app's native side: push, notifications, the vault and the fingerprint (contract in src/native/types.ts). */
@CapacitorPlugin(
        name = "BifrostNative",
        permissions = {@Permission(alias = "notifications", strings = {Manifest.permission.POST_NOTIFICATIONS})})
public class BifrostNativePlugin extends Plugin {
    private static final String INSTANCE = "default";
    private static volatile BifrostNativePlugin live;

    @Override
    public void load() {
        live = this;
        Notifier.ensureChannels(getContext());
    }

    @Override
    protected void handleOnDestroy() {
        if (live == this) live = null;
    }

    // ── events from the push service (false when no WebView is listening) ──

    static boolean emitEndpoint(String url, String p256dh, String auth) {
        BifrostNativePlugin plugin = live;
        if (plugin == null || plugin.getBridge() == null) return false;
        JSObject data = new JSObject();
        data.put("url", url);
        data.put("p256dh", p256dh);
        data.put("auth", auth);
        plugin.notifyListeners("pushEndpoint", data, true);
        return true;
    }

    static boolean emitPayload(JSONObject payload) {
        BifrostNativePlugin plugin = live;
        if (plugin == null || plugin.getBridge() == null || !plugin.hasListeners("pushReceived")) return false;
        try {
            plugin.notifyListeners("pushReceived", JSObject.fromJSONObject(payload));
            return true;
        } catch (Exception e) {
            return false;
        }
    }

    static void emitFailure(String reason) {
        BifrostNativePlugin plugin = live;
        if (plugin == null) return;
        JSObject data = new JSObject();
        data.put("reason", reason);
        plugin.notifyListeners("pushRegistrationFailed", data, true);
    }

    static void emitUnregistered() {
        BifrostNativePlugin plugin = live;
        if (plugin != null) plugin.notifyListeners("pushUnregistered", new JSObject(), true);
    }

    // ── notification permission ──

    private String permissionState() {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU) {
            return NotificationManagerCompat.from(getContext()).areNotificationsEnabled() ? "granted" : "denied";
        }
        PermissionState state = getPermissionState("notifications");
        if (state == PermissionState.GRANTED) return "granted";
        if (state == PermissionState.DENIED) return "denied";
        return "prompt";
    }

    @PluginMethod
    public void notificationPermission(PluginCall call) {
        JSObject out = new JSObject();
        out.put("state", permissionState());
        call.resolve(out);
    }

    @PluginMethod
    public void requestNotificationPermission(PluginCall call) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU || "granted".equals(permissionState())) {
            permissionAnswer(call);
            return;
        }
        requestPermissionForAlias("notifications", call, "permissionAnswer");
    }

    @PermissionCallback
    private void permissionAnswer(PluginCall call) {
        JSObject out = new JSObject();
        out.put("state", "granted".equals(permissionState()) ? "granted" : "denied");
        call.resolve(out);
    }

    // ── UnifiedPush ──

    private String labelOf(String packageName) {
        PackageManager pm = getContext().getPackageManager();
        try {
            ApplicationInfo info = pm.getApplicationInfo(packageName, 0);
            return pm.getApplicationLabel(info).toString();
        } catch (PackageManager.NameNotFoundException e) {
            return packageName;
        }
    }

    private String currentDistributor() {
        String ack = UnifiedPush.getAckDistributor(getContext());
        return ack != null ? ack : UnifiedPush.getSavedDistributor(getContext());
    }

    @PluginMethod
    public void pushDistributors(PluginCall call) {
        JSArray list = new JSArray();
        for (String id : UnifiedPush.getDistributors(getContext())) {
            if (id.equals(getContext().getPackageName())) continue;
            JSObject entry = new JSObject();
            entry.put("id", id);
            entry.put("name", labelOf(id));
            list.put(entry);
        }
        JSObject out = new JSObject();
        out.put("distributors", list);
        out.put("current", currentDistributor());
        call.resolve(out);
    }

    @PluginMethod
    public void pushRegister(PluginCall call) {
        String vapid = call.getString("vapid");
        if (vapid == null || vapid.isEmpty()) {
            call.reject("VAPID_REQUIRED");
            return;
        }
        Context context = getContext();
        String chosen = call.getString("distributor");
        if (chosen == null) chosen = currentDistributor();
        if (chosen == null) {
            List<String> available = new java.util.ArrayList<>(UnifiedPush.getDistributors(context));
            available.remove(context.getPackageName());
            if (available.isEmpty()) {
                emitFailure("NO_DISTRIBUTOR");
                call.resolve();
                return;
            }
            chosen = available.get(0);
        }
        UnifiedPush.saveDistributor(context, chosen);
        try {
            UnifiedPush.register(context, INSTANCE, context.getString(R.string.app_name), vapid);
        } catch (Exception e) {
            call.reject("VAPID_REQUIRED");
            return;
        }
        call.resolve();
    }

    @PluginMethod
    public void pushUnregister(PluginCall call) {
        UnifiedPush.unregister(getContext(), INSTANCE);
        BifrostPushService.prefs(getContext()).edit().remove("endpoint").apply();
        call.resolve();
    }

    @PluginMethod
    public void pushStatus(PluginCall call) {
        JSObject out = new JSObject();
        String host = BifrostPushService.endpointHost(getContext());
        out.put("registered", host != null);
        out.put("distributor", currentDistributor());
        out.put("endpointHost", host);
        call.resolve(out);
    }

    @PluginMethod
    public void drainReceived(PluginCall call) {
        JSONArray items = Received.drain(getContext());
        JSArray list = new JSArray();
        for (int i = 0; i < items.length(); i++) list.put(items.opt(i));
        JSObject out = new JSObject();
        out.put("items", list);
        call.resolve(out);
    }

    @PluginMethod
    public void cancelNotifications(PluginCall call) {
        JSArray ids = call.getArray("ids", new JSArray());
        Notifier.cancel(getContext(), ids);
        call.resolve();
    }

    // ── vault ──

    @PluginMethod
    public void vaultSet(PluginCall call) {
        try {
            Vault.set(getContext(), call.getString("key", ""), call.getString("value", ""));
            call.resolve();
        } catch (Exception e) {
            call.reject("vault unavailable", e);
        }
    }

    @PluginMethod
    public void vaultGet(PluginCall call) {
        JSObject out = new JSObject();
        String value = Vault.get(getContext(), call.getString("key", ""));
        out.put("value", value == null ? JSObject.NULL : value);
        call.resolve(out);
    }

    @PluginMethod
    public void vaultDelete(PluginCall call) {
        Vault.delete(getContext(), call.getString("key", ""));
        call.resolve();
    }

    // ── fingerprint or screen lock before a write ──

    @PluginMethod
    public void authenticate(PluginCall call) {
        int authenticators = Build.VERSION.SDK_INT >= Build.VERSION_CODES.R
                ? BiometricManager.Authenticators.BIOMETRIC_STRONG | BiometricManager.Authenticators.DEVICE_CREDENTIAL
                : BiometricManager.Authenticators.BIOMETRIC_WEAK | BiometricManager.Authenticators.DEVICE_CREDENTIAL;
        int can = BiometricManager.from(getContext()).canAuthenticate(authenticators);
        if (can != BiometricManager.BIOMETRIC_SUCCESS) {
            // No lock set on the phone: nothing to ask; the confirmation sheet stands alone.
            JSObject out = new JSObject();
            out.put("ok", true);
            call.resolve(out);
            return;
        }
        String title = call.getString("title", "Bifrost");
        String subtitle = call.getString("subtitle");
        getActivity().runOnUiThread(() -> {
            BiometricPrompt.PromptInfo.Builder info = new BiometricPrompt.PromptInfo.Builder()
                    .setTitle(title)
                    .setAllowedAuthenticators(authenticators);
            if (subtitle != null) info.setSubtitle(subtitle);
            BiometricPrompt prompt = new BiometricPrompt(getActivity(), ContextCompat.getMainExecutor(getContext()),
                    new BiometricPrompt.AuthenticationCallback() {
                        @Override
                        public void onAuthenticationSucceeded(BiometricPrompt.AuthenticationResult result) {
                            JSObject out = new JSObject();
                            out.put("ok", true);
                            call.resolve(out);
                        }

                        @Override
                        public void onAuthenticationError(int code, CharSequence message) {
                            JSObject out = new JSObject();
                            out.put("ok", false);
                            boolean cancelled = code == BiometricPrompt.ERROR_USER_CANCELED
                                    || code == BiometricPrompt.ERROR_NEGATIVE_BUTTON
                                    || code == BiometricPrompt.ERROR_CANCELED;
                            if (!cancelled) out.put("error", message.toString());
                            call.resolve(out);
                        }
                    });
            prompt.authenticate(info.build());
        });
    }

    @PluginMethod
    public void deviceInfo(PluginCall call) {
        String maker = Build.MANUFACTURER == null ? "" : Build.MANUFACTURER;
        String model = Build.MODEL == null ? "Android" : Build.MODEL;
        String name = model.toLowerCase(Locale.ROOT).startsWith(maker.toLowerCase(Locale.ROOT)) ? model : maker + " " + model;
        if (!name.isEmpty()) name = Character.toUpperCase(name.charAt(0)) + name.substring(1);
        String version = "dev";
        try {
            version = getContext().getPackageManager().getPackageInfo(getContext().getPackageName(), 0).versionName;
        } catch (PackageManager.NameNotFoundException ignored) {
            // the app always finds itself
        }
        JSObject out = new JSObject();
        out.put("model", name.trim());
        out.put("platform", "android");
        out.put("appVersion", version);
        call.resolve(out);
    }
}
