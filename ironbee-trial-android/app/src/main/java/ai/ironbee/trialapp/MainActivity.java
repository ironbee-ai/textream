package ai.ironbee.trialapp;

import android.app.Activity;
import android.os.Bundle;
import android.text.InputType;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.TextView;

import java.io.IOException;

import okhttp3.Call;
import okhttp3.Callback;
import okhttp3.OkHttpClient;
import okhttp3.Request;
import okhttp3.Response;

/** A sign-in form and one request made with OkHttp: what the trial types into, taps and captures. */
public class MainActivity extends Activity {
    private final OkHttpClient client = new OkHttpClient();

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setPadding(48, 96, 48, 48);

        final EditText email = new EditText(this);
        email.setHint("Email");
        email.setContentDescription("Email");
        email.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_EMAIL_ADDRESS);
        root.addView(email);

        final EditText password = new EditText(this);
        password.setHint("Password");
        password.setContentDescription("Password");
        password.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_PASSWORD);
        root.addView(password);

        final TextView status = new TextView(this);
        status.setText("Signed out");
        status.setContentDescription("Status");
        status.setTextSize(18);

        Button signIn = new Button(this);
        signIn.setText("Sign in");
        signIn.setAllCaps(false);
        signIn.setOnClickListener(view -> {
            boolean ok = password.getText().length() >= 8;
            status.setText(ok ? "Signed in as " + email.getText() : "Password too short");
        });
        root.addView(signIn);

        Button fetch = new Button(this);
        fetch.setText("Fetch");
        fetch.setAllCaps(false);
        fetch.setOnClickListener(view -> {
            status.setText("Fetching");
            Request request = new Request.Builder()
                    .url("https://example.com/?from=trialapp")
                    .header("X-Trial", "1")
                    .build();
            client.newCall(request).enqueue(new Callback() {
                @Override
                public void onFailure(Call call, IOException error) {
                    runOnUiThread(() -> status.setText("Fetch failed: " + error.getMessage()));
                }

                @Override
                public void onResponse(Call call, Response response) throws IOException {
                    final int code = response.code();
                    final int length = response.body() == null ? 0 : response.body().string().length();
                    runOnUiThread(() -> status.setText("Fetched " + code + ", " + length + " chars"));
                }
            });
        });
        root.addView(fetch);
        root.addView(status);
        setContentView(root);
    }
}
