package fixwire.interop;

import java.io.FileInputStream;
import java.io.InputStream;
import java.util.List;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;

import quickfix.ApplicationAdapter;
import quickfix.DefaultMessageFactory;
import quickfix.FieldNotFound;
import quickfix.FileLogFactory;
import quickfix.FileStoreFactory;
import quickfix.IncorrectDataFormat;
import quickfix.IncorrectTagValue;
import quickfix.Initiator;
import quickfix.LogFactory;
import quickfix.Message;
import quickfix.MessageFactory;
import quickfix.MessageStoreFactory;
import quickfix.Session;
import quickfix.SessionID;
import quickfix.SessionSettings;
import quickfix.SocketInitiator;
import quickfix.UnsupportedMessageType;
import quickfix.field.MsgType;

/**
 * A minimal QuickFIX/J initiator: log on, stay connected past one heartbeat
 * interval, log out, and exit non-zero if any of that did not happen.
 *
 * <p>This exists to prove FIXwire interoperates with a third-party FIX 4.4
 * engine. It is not part of the library and is built and run only by
 * {@code interop/run.sh}.
 */
public final class InteropInitiator {

    private static final long LOGON_TIMEOUT_SECONDS = 20;
    private static final long HEARTBEAT_WAIT_SECONDS = 7;
    private static final long LOGOUT_TIMEOUT_SECONDS = 10;

    private InteropInitiator() {
    }

    public static void main(String[] args) throws Exception {
        String configPath = args.length > 0 ? args[0] : "/app/initiator.cfg";
        CountDownLatch loggedOn = new CountDownLatch(1);
        CountDownLatch loggedOut = new CountDownLatch(1);

        ApplicationAdapter application = new ApplicationAdapter() {
            @Override
            public void onCreate(SessionID sessionId) {
                System.out.println("INTEROP create " + sessionId);
            }

            @Override
            public void onLogon(SessionID sessionId) {
                System.out.println("INTEROP logon " + sessionId);
                loggedOn.countDown();
            }

            @Override
            public void onLogout(SessionID sessionId) {
                System.out.println("INTEROP logout " + sessionId);
                loggedOut.countDown();
            }

            @Override
            public void fromApp(Message message, SessionID sessionId)
                    throws FieldNotFound, IncorrectDataFormat,
                    IncorrectTagValue, UnsupportedMessageType {
                System.out.println(
                        "INTEROP app " + message.getHeader().getString(MsgType.FIELD));
            }
        };

        SessionSettings settings;
        try (InputStream input = new FileInputStream(configPath)) {
            settings = new SessionSettings(input);
        }

        MessageStoreFactory storeFactory = new FileStoreFactory(settings);
        LogFactory logFactory = new FileLogFactory(settings);
        MessageFactory messageFactory = new DefaultMessageFactory();
        Initiator initiator = new SocketInitiator(
                application, storeFactory, settings, logFactory, messageFactory);

        boolean passed = false;
        initiator.start();
        try {
            if (!loggedOn.await(LOGON_TIMEOUT_SECONDS, TimeUnit.SECONDS)) {
                System.err.println("INTEROP no-logon");
            } else {
                // Let the session run past one heartbeat interval. QuickFIX/J
                // sends the Heartbeat; FIXwire logs it at DEBUG.
                Thread.sleep(HEARTBEAT_WAIT_SECONDS * 1000L);

                List<SessionID> sessions = initiator.getSessions();
                for (SessionID sessionId : sessions) {
                    Session session = Session.lookupSession(sessionId);
                    if (session != null && session.isLoggedOn()) {
                        session.logout("interop complete");
                    }
                }

                if (!loggedOut.await(LOGOUT_TIMEOUT_SECONDS, TimeUnit.SECONDS)) {
                    System.err.println("INTEROP no-logout");
                } else {
                    passed = true;
                }
            }
        } finally {
            initiator.stop();
        }

        if (!passed) {
            System.exit(1);
        }
        System.out.println("INTEROP success");
    }
}
