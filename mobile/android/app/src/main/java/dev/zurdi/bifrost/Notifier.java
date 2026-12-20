package dev.zurdi.bifrost;

import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.content.SharedPreferences;
import android.net.Uri;
import android.os.Build;

import androidx.core.app.NotificationCompat;
import androidx.core.app.NotificationManagerCompat;
import androidx.core.content.ContextCompat;

import org.json.JSONArray;
import org.json.JSONObject;

/**
 * The phone's notifications for hub payloads (docs/notifications.md F19 payload v1).
 *
 * A notification with a tag takes the tag's one slot, so a newer message about the same thing
 * (a deploy, a node) replaces the older one; without a tag the hub id is the slot.
 */
final class Notifier {
    static final String ALERTS = "bifrost-alerts";
    static final String DEPLOYS = "bifrost-deploys";
    static final String AGENTS = "bifrost-agents";
    static final String INFO = "bifrost-info";

    /** Never rename a channel id once shipped: the user's settings hang on it. */
    private static final String[] IDS = {ALERTS, DEPLOYS, AGENTS, INFO};
    private static final int TAG_SLOT = 1;
    private static final String PREFS = "bf_shown";

    private Notifier() {}

    static void ensureChannels(Context context) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return;
        NotificationManager manager = context.getSystemService(NotificationManager.class);
        if (manager == null) return;
        NotificationChannel alerts = new NotificationChannel(ALERTS, context.getString(R.string.channel_alerts), NotificationManager.IMPORTANCE_HIGH);
        alerts.setDescription(context.getString(R.string.channel_alerts_description));
        alerts.enableVibration(true);
        NotificationChannel deploys = new NotificationChannel(DEPLOYS, context.getString(R.string.channel_deploys), NotificationManager.IMPORTANCE_DEFAULT);
        deploys.setDescription(context.getString(R.string.channel_deploys_description));
        NotificationChannel agents = new NotificationChannel(AGENTS, context.getString(R.string.channel_agents), NotificationManager.IMPORTANCE_DEFAULT);
        agents.setDescription(context.getString(R.string.channel_agents_description));
        NotificationChannel info = new NotificationChannel(INFO, context.getString(R.string.channel_info), NotificationManager.IMPORTANCE_LOW);
        info.setDescription(context.getString(R.string.channel_info_description));
        for (NotificationChannel channel : new NotificationChannel[] {alerts, deploys, agents, info}) {
            manager.createNotificationChannel(channel);
        }
    }

    static String channelOf(String channel) {
        String id = "bifrost-" + (channel == null ? "info" : channel);
        for (String known : IDS) if (known.equals(id)) return id;
        return INFO;
    }

    private static PendingIntent open(Context context, Uri uri, int requestCode) {
        Intent intent = new Intent(Intent.ACTION_VIEW, uri, context, MainActivity.class);
        intent.addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        return PendingIntent.getActivity(context, requestCode, intent, PendingIntent.FLAG_IMMUTABLE | PendingIntent.FLAG_UPDATE_CURRENT);
    }

    static void show(Context context, JSONObject payload) {
        if (!NotificationManagerCompat.from(context).areNotificationsEnabled()) return;
        boolean test = "test".equals(payload.optString("type"));
        int id = payload.optInt("id", 0);
        String tag = payload.optString("tag", "");
        String title = payload.optString("title", "Bifrost");
        String body = payload.optString("body", "");
        Uri uri = Uri.parse("dev.zurdi.bifrost://notification/" + id);

        NotificationCompat.Builder builder = new NotificationCompat.Builder(context, test ? INFO : channelOf(payload.optString("channel", null)))
                .setSmallIcon(R.drawable.ic_stat_bifrost)
                .setColor(ContextCompat.getColor(context, R.color.bf_accent))
                .setContentTitle(title)
                .setContentText(body)
                .setStyle(new NotificationCompat.BigTextStyle().bigText(body))
                .setAutoCancel(true)
                .setWhen(payload.optLong("ts", System.currentTimeMillis() / 1000) * 1000)
                .setShowWhen(true);
        String sub = join(payload.optString("project", ""), payload.optString("host", ""));
        if (!sub.isEmpty()) builder.setSubText(sub);
        if (!test) {
            builder.setContentIntent(open(context, uri, id * 4));
            JSONArray actions = payload.optJSONArray("actions");
            for (int i = 0; actions != null && i < Math.min(3, actions.length()); i++) {
                JSONObject action = actions.optJSONObject(i);
                if (action == null) continue;
                Uri target = uri.buildUpon().appendQueryParameter("action", action.optString("id")).build();
                builder.addAction(0, action.optString("label"), open(context, target, id * 4 + 1 + i));
            }
        }

        try {
            if (!tag.isEmpty() && !test) {
                NotificationManagerCompat.from(context).notify(tag, TAG_SLOT, builder.build());
                prefs(context).edit().putString(String.valueOf(id), tag).putInt("tag:" + tag, id).apply();
            } else {
                NotificationManagerCompat.from(context).notify(test ? -1 : id, builder.build());
            }
        } catch (SecurityException e) {
            // Permission withdrawn between the check and the call: nothing to show.
        }
    }

    /** Read elsewhere: those notifications go (a tag's slot only if it still shows that id). */
    static void cancel(Context context, JSONArray ids) {
        NotificationManagerCompat manager = NotificationManagerCompat.from(context);
        SharedPreferences prefs = prefs(context);
        SharedPreferences.Editor edit = prefs.edit();
        for (int i = 0; i < ids.length(); i++) {
            int id = ids.optInt(i, -1);
            if (id < 0) continue;
            String tag = prefs.getString(String.valueOf(id), null);
            if (tag == null) {
                manager.cancel(id);
                continue;
            }
            if (prefs.getInt("tag:" + tag, -1) == id) {
                manager.cancel(tag, TAG_SLOT);
                edit.remove("tag:" + tag);
            }
            edit.remove(String.valueOf(id));
        }
        edit.apply();
    }

    private static SharedPreferences prefs(Context context) {
        return context.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }

    private static String join(String a, String b) {
        if (a.isEmpty() || "null".equals(a)) return "null".equals(b) ? "" : b;
        if (b.isEmpty() || "null".equals(b)) return a;
        return a + " · " + b;
    }
}
