package com.equivgate.runtime;

import com.sun.jdi.AbsentInformationException;
import com.sun.jdi.Bootstrap;
import com.sun.jdi.Location;
import com.sun.jdi.ReferenceType;
import com.sun.jdi.VirtualMachine;
import com.sun.jdi.connect.Connector;
import com.sun.jdi.connect.LaunchingConnector;
import com.sun.jdi.event.BreakpointEvent;
import com.sun.jdi.event.ClassPrepareEvent;
import com.sun.jdi.event.Event;
import com.sun.jdi.event.EventQueue;
import com.sun.jdi.event.EventSet;
import com.sun.jdi.event.VMDeathEvent;
import com.sun.jdi.event.VMDisconnectEvent;
import com.sun.jdi.request.BreakpointRequest;
import com.sun.jdi.request.ClassPrepareRequest;
import com.sun.jdi.request.EventRequest;
import com.sun.jdi.request.EventRequestManager;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;

/**
 * Launches EquivGateRunner under JDI and records executed line numbers across all legacy source files.
 * Each line fires at most one BreakpointEvent before its request is disabled, keeping overhead near zero.
 */
public final class JdiLineTracer {
    private static final int MULTI_FILE_STRIDE = 100_000;
    private static final String[] EXCLUDED_PREFIXES = {
        "java.*", "javax.*", "jdk.*", "sun.*", "com.sun.*", "com.equivgate.runtime.*"
    };

    private JdiLineTracer() {}

    public static void main(String[] args) throws Exception {
        if (args.length < 5) {
            System.err.println("Usage: JdiLineTracer <classpath> <targetClass> <inputJson> <outputJson> <coverageJson>");
            System.exit(2);
        }
        String cp = args[0];
        String targetClass = args[1];
        String inputPath = args[2];
        String outputPath = args[3];
        String coveragePath = args[4];

        Map<String, Integer> sourceIndex = loadSourceIndex(Path.of(inputPath));

        LaunchingConnector connector = Bootstrap.virtualMachineManager().defaultConnector();
        Map<String, Connector.Argument> launchArgs = connector.defaultArguments();
        launchArgs.get("options").setValue("-cp " + quoteArg(cp));
        launchArgs.get("main").setValue(
                EquivGateRunner.class.getName() + " " + quoteArg(inputPath) + " " + quoteArg(outputPath)
        );
        VirtualMachine vm = connector.launch(launchArgs);
        Process proc = vm.process();
        Thread cleanupHook = new Thread(() -> {
            if (proc.isAlive()) {
                proc.destroyForcibly();
            }
        }, "jdi-child-cleanup");
        Runtime.getRuntime().addShutdownHook(cleanupHook);

        ByteArrayOutputStream childOut = new ByteArrayOutputStream();
        ByteArrayOutputStream childErr = new ByteArrayOutputStream();
        Thread outThread = drain(proc.getInputStream(), childOut);
        Thread errThread = drain(proc.getErrorStream(), childErr);

        EventRequestManager erm = vm.eventRequestManager();
        ClassPrepareRequest cpr = erm.createClassPrepareRequest();
        if (sourceIndex.isEmpty()) {
            cpr.addClassFilter(targetClass);
        } else {
            for (String prefix : EXCLUDED_PREFIXES) {
                cpr.addClassExclusionFilter(prefix);
            }
        }
        cpr.enable();

        Set<Integer> totalLines = new TreeSet<>();
        Set<Integer> hitLines = new TreeSet<>();

        int exitCode;
        try {
            vm.resume();
            EventQueue eq = vm.eventQueue();
            boolean running = true;
            while (running) {
                EventSet es = eq.remove();
                for (Event ev : es) {
                    if (ev instanceof ClassPrepareEvent cpe) {
                        registerClassBreakpoints(cpe.referenceType(), sourceIndex, erm, totalLines);
                    } else if (ev instanceof BreakpointEvent bpe) {
                        Object lineId = bpe.request().getProperty("lineId");
                        if (lineId instanceof Integer id) {
                            hitLines.add(id);
                        } else {
                            int ln = bpe.location().lineNumber();
                            if (ln > 0) {
                                hitLines.add(ln);
                            }
                        }
                        bpe.request().disable();
                    } else if (ev instanceof VMDeathEvent || ev instanceof VMDisconnectEvent) {
                        running = false;
                    }
                }
                if (running) {
                    es.resume();
                }
            }

            exitCode = proc.waitFor();
            outThread.join(2000);
            errThread.join(2000);
        } finally {
            try {
                Runtime.getRuntime().removeShutdownHook(cleanupHook);
            } catch (IllegalStateException ignored) {
            }
            if (proc.isAlive()) {
                proc.destroyForcibly();
            }
        }

        String outText = childOut.toString(StandardCharsets.UTF_8);
        String errText = childErr.toString(StandardCharsets.UTF_8);
        if (!outText.isEmpty()) {
            System.out.print(outText);
        }
        if (!errText.isEmpty()) {
            System.err.print(errText);
        }

        Map<String, Object> cov = new LinkedHashMap<>();
        cov.put("total", new ArrayList<>(totalLines));
        cov.put("covered", new ArrayList<>(hitLines));
        Files.writeString(Path.of(coveragePath), Json.stringify(cov), StandardCharsets.UTF_8);

        if (exitCode != 0) {
            System.exit(exitCode);
        }
    }

    private static Map<String, Integer> loadSourceIndex(Path inputPath) throws IOException {
        Map<String, Object> payload = Json.asMap(Json.parse(Files.readString(inputPath, StandardCharsets.UTF_8)));
        Object raw = payload.get("legacy_sources");
        Map<String, Integer> index = new LinkedHashMap<>();
        if (raw instanceof List<?> list) {
            List<String> sorted = new ArrayList<>();
            for (Object item : list) {
                sorted.add(Json.asString(item).replace('\\', '/'));
            }
            sorted.sort(String::compareTo);
            for (int i = 0; i < sorted.size(); i++) {
                index.put(sorted.get(i), i);
            }
        }
        return index;
    }

    private static void registerClassBreakpoints(
            ReferenceType rt,
            Map<String, Integer> sourceIndex,
            EventRequestManager erm,
            Set<Integer> totalLines
    ) {
        Integer fileIdx = null;
        if (!sourceIndex.isEmpty()) {
            try {
                for (String sp : rt.sourcePaths(null)) {
                    String norm = sp.replace('\\', '/');
                    if (sourceIndex.containsKey(norm)) {
                        fileIdx = sourceIndex.get(norm);
                        break;
                    }
                }
            } catch (AbsentInformationException ignored) {
                return;
            }
            if (fileIdx == null) {
                return;
            }
        }

        List<Location> locations;
        try {
            locations = rt.allLineLocations();
        } catch (AbsentInformationException ignored) {
            return;
        }
        boolean multiFile = sourceIndex.size() > 1 && fileIdx != null;
        for (Location loc : locations) {
            if (loc.method().isConstructor() && loc.method().bytecodes().length <= 5) {
                continue;
            }
            int ln = loc.lineNumber();
            if (ln <= 0) {
                continue;
            }
            int lineId = multiFile ? (fileIdx + 1) * MULTI_FILE_STRIDE + ln : ln;
            totalLines.add(lineId);
            BreakpointRequest bp = erm.createBreakpointRequest(loc);
            bp.putProperty("lineId", lineId);
            bp.setSuspendPolicy(EventRequest.SUSPEND_EVENT_THREAD);
            bp.enable();
        }
    }

    private static String quoteArg(String value) {
        return "\"" + value.replace("\\", "\\\\").replace("\"", "\\\"") + "\"";
    }

    private static Thread drain(InputStream in, ByteArrayOutputStream target) {
        Thread t = new Thread(() -> {
            byte[] buf = new byte[4096];
            try {
                int n;
                while ((n = in.read(buf)) != -1) {
                    target.write(buf, 0, n);
                }
            } catch (IOException ignored) {
            }
        }, "jdi-stream-drain");
        t.setDaemon(true);
        t.start();
        return t;
    }
}
