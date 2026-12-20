package dev.zurdi.bifrost;

import android.os.Bundle;

import com.getcapacitor.BridgeActivity;

public class MainActivity extends BridgeActivity {
    @Override
    protected void onCreate(Bundle savedInstanceState) {
        registerPlugin(BifrostNativePlugin.class);
        super.onCreate(savedInstanceState);
        Notifier.ensureChannels(this);
    }
}
