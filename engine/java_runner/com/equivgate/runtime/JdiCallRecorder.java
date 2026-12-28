package com.equivgate.runtime;

import com.sun.jdi.AbsentInformationException;
import com.sun.jdi.BooleanValue;
import com.sun.jdi.Bootstrap;
import com.sun.jdi.ByteValue;
import com.sun.jdi.CharValue;
import com.sun.jdi.ClassLoaderReference;
import com.sun.jdi.ClassObjectReference;
import com.sun.jdi.ClassType;
import com.sun.jdi.DoubleValue;
import com.sun.jdi.Field;
import com.sun.jdi.FloatValue;
import com.sun.jdi.IntegerValue;
import com.sun.jdi.Location;
import com.sun.jdi.LongValue;
import com.sun.jdi.Method;
import com.sun.jdi.ObjectReference;
import com.sun.jdi.ReferenceType;
import com.sun.jdi.ShortValue;
import com.sun.jdi.StackFrame;
import com.sun.jdi.StringReference;
import com.sun.jdi.ThreadReference;
import com.sun.jdi.Value;
import com.sun.jdi.VirtualMachine;
import com.sun.jdi.VoidValue;
import com.sun.jdi.connect.Connector;
import com.sun.jdi.connect.LaunchingConnector;
import com.sun.jdi.event.ClassPrepareEvent;
import com.sun.jdi.event.Event;
import com.sun.jdi.event.EventQueue;
import com.sun.jdi.event.EventSet;
import com.sun.jdi.event.ExceptionEvent;
import com.sun.jdi.event.MethodEntryEvent;
import com.sun.jdi.event.MethodExitEvent;
import com.sun.jdi.event.VMDeathEvent;
import com.sun.jdi.event.VMDisconnectEvent;
import com.sun.jdi.request.ClassPrepareRequest;
import com.sun.jdi.request.EventRequest;
import com.sun.jdi.request.EventRequestManager;
import com.sun.jdi.request.ExceptionRequest;
import com.sun.jdi.request.MethodEntryRequest;
import com.sun.jdi.request.MethodExitRequest;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.nio.file.StandardCopyOption;
import java.util.ArrayDeque;
import java.util.ArrayList;
import java.util.Deque;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Launches EquivGateRunner under JDI and records every call into a static legacy method that crosses a
 * source-file boundary (one legacy file calling another, or the runner calling the entry point): the
 * arguments, the result or the exception type, and the enclosing recorded call. Calls that receive the
 * state handle also get a copy of the database before and after. Values are encoded inside the legacy
 * JVM by {@link CallCodec}, so BigDecimal scale and map contents are kept exactly.
 *
 * "database" is set on every call during which the database was used, also through a client that it was not given.
 *
 * Output: {"calls": [{id, parent, case, file, function, args, outcome, state?, database?}], "constants": {file: {name: value}}}.
 */
public final class JdiCallRecorder {
    private static final String[] EXCLUDED_PREFIXES = {
        "java.*", "javax.*", "jdk.*", "sun.*", "com.sun.*", "com.equivgate.runtime.*"
    };
    private static final String CODEC = "com.equivgate.runtime.CallCodec";
    private static final String DATABASE = "com.equivgate.runtime.SqliteClient";

    private final VirtualMachine vm;
    private final EventRequestManager erm;
    private final Map<String, String> sourceIndex;  // "com/x/Foo.java" -> itself (legacy files)
    private final Map<ReferenceType, String> fileOf = new HashMap<>();
    private final Map<ThreadReference, Deque<Frame>> stacks = new HashMap<>();
    private final List<Map<String, Object>> calls = new ArrayList<>();
    private final Map<String, Map<String, Object>> constants = new LinkedHashMap<>();
    private final Path dbPath;
    private final Path snapshotDir;
    private ExceptionRequest exceptionRequest;
    private ClassType codecType;
    private Method codecEncode;
    private int nextId = 0;
    private int cases = 0;

    private static final class Frame {
        final int depth;
        final Map<String, Object> call;  // null when this method call is not recorded
        String raised;

        Frame(int depth, Map<String, Object> call) {
            this.depth = depth;
            this.call = call;
        }
    }

    private JdiCallRecorder(VirtualMachine vm, Map<String, String> sourceIndex, Path dbPath, Path snapshotDir) {
        this.vm = vm;
        this.erm = vm.eventRequestManager();
        this.sourceIndex = sourceIndex;
        this.dbPath = dbPath;
        this.snapshotDir = snapshotDir;
    }

    public static void main(String[] args) throws Exception {
        if (args.length < 5) {
            System.err.println("Usage: JdiCallRecorder <classpath> <inputJson> <outputJson> <callsJson> <snapshotDir>");
            System.exit(2);
        }
        String cp = args[0];
        Path inputPath = Path.of(args[1]);
        String outputPath = args[2];
        Path callsPath = Path.of(args[3]);
        Path snapshotDir = Path.of(args[4]);
        Files.createDirectories(snapshotDir);

        Map<String, Object> payload = Json.asMap(Json.parse(Files.readString(inputPath, StandardCharsets.UTF_8)));
        Map<String, String> sourceIndex = new LinkedHashMap<>();
        for (Object item : Json.asList(payload.get("legacy_sources"))) {
            String rel = Json.asString(item).replace('\\', '/');
            sourceIndex.put(rel, rel);
        }
        Path dbPath = Path.of(Json.asString(payload.get("db_path")));

        LaunchingConnector connector = Bootstrap.virtualMachineManager().defaultConnector();
        Map<String, Connector.Argument> launchArgs = connector.defaultArguments();
        launchArgs.get("options").setValue("-cp " + quote(cp));
        launchArgs.get("main").setValue(EquivGateRunner.class.getName() + " " + quote(inputPath.toString()) + " " + quote(outputPath));
        VirtualMachine vm = connector.launch(launchArgs);
        Process proc = vm.process();
        Thread cleanup = new Thread(() -> {
            if (proc.isAlive()) {
                proc.destroyForcibly();
            }
        }, "jdi-recorder-cleanup");
        Runtime.getRuntime().addShutdownHook(cleanup);
        ByteArrayOutputStream childOut = new ByteArrayOutputStream();
        ByteArrayOutputStream childErr = new ByteArrayOutputStream();
        Thread outThread = drain(proc.getInputStream(), childOut);
        Thread errThread = drain(proc.getErrorStream(), childErr);

        JdiCallRecorder recorder = new JdiCallRecorder(vm, sourceIndex, dbPath, snapshotDir);
        int exitCode;
        try {
            recorder.run();
            exitCode = proc.waitFor();
            outThread.join(2000);
            errThread.join(2000);
        } finally {
            try {
                Runtime.getRuntime().removeShutdownHook(cleanup);
            } catch (IllegalStateException ignored) {
            }
            if (proc.isAlive()) {
                proc.destroyForcibly();
            }
        }
        System.out.print(childOut.toString(StandardCharsets.UTF_8));
        System.err.print(childErr.toString(StandardCharsets.UTF_8));

        Map<String, Object> out = new LinkedHashMap<>();
        out.put("calls", recorder.calls);
        out.put("constants", recorder.constants);
        Files.writeString(callsPath, Json.stringify(out), StandardCharsets.UTF_8);
        if (exitCode != 0) {
            System.exit(exitCode);
        }
    }

    private void run() throws Exception {
        ClassPrepareRequest cpr = erm.createClassPrepareRequest();
        for (String prefix : EXCLUDED_PREFIXES) {
            cpr.addClassExclusionFilter(prefix);
        }
        cpr.enable();
        ClassPrepareRequest database = erm.createClassPrepareRequest();
        database.addClassFilter(DATABASE);
        database.enable();
        exceptionRequest = erm.createExceptionRequest(null, true, true);
        exceptionRequest.setSuspendPolicy(EventRequest.SUSPEND_EVENT_THREAD);
        exceptionRequest.enable();

        vm.resume();
        EventQueue queue = vm.eventQueue();
        boolean running = true;
        while (running) {
            EventSet set = queue.remove();
            for (Event ev : set) {
                if (ev instanceof ClassPrepareEvent cpe) {
                    prepared(cpe.referenceType());
                } else if (ev instanceof MethodEntryEvent me) {
                    entered(me);
                } else if (ev instanceof MethodExitEvent mx) {
                    exited(mx);
                } else if (ev instanceof ExceptionEvent ex) {
                    thrown(ex);
                } else if (ev instanceof VMDeathEvent || ev instanceof VMDisconnectEvent) {
                    running = false;
                }
            }
            if (running) {
                set.resume();
            }
        }
    }

    private void prepared(ReferenceType rt) {
        if (rt.name().equals(DATABASE)) {
            MethodEntryRequest used = erm.createMethodEntryRequest();
            used.addClassFilter(rt);
            used.setSuspendPolicy(EventRequest.SUSPEND_EVENT_THREAD);
            used.enable();
            return;
        }
        String file = legacyFile(rt);
        if (file == null) {
            return;
        }
        fileOf.put(rt, file);
        MethodEntryRequest entry = erm.createMethodEntryRequest();
        entry.addClassFilter(rt);
        entry.setSuspendPolicy(EventRequest.SUSPEND_EVENT_THREAD);
        entry.enable();
        MethodExitRequest exit = erm.createMethodExitRequest();
        exit.addClassFilter(rt);
        exit.setSuspendPolicy(EventRequest.SUSPEND_EVENT_THREAD);
        exit.enable();
    }

    private String legacyFile(ReferenceType rt) {
        if (rt == null) {
            return null;
        }
        if (fileOf.containsKey(rt)) {
            return fileOf.get(rt);
        }
        try {
            for (String sp : rt.sourcePaths(null)) {
                String norm = sp.replace('\\', '/');
                if (sourceIndex.containsKey(norm)) {
                    return norm;
                }
            }
        } catch (AbsentInformationException ignored) {
        }
        return null;
    }

    private Deque<Frame> stack(ThreadReference thread) {
        return stacks.computeIfAbsent(thread, t -> new ArrayDeque<>());
    }

    private static boolean recordable(Method m) {
        return m.isStatic() && !m.isConstructor() && !m.isStaticInitializer() && !m.isSynthetic() && !m.isBridge();
    }

    private void entered(MethodEntryEvent ev) throws Exception {
        ThreadReference thread = ev.thread();
        Deque<Frame> stack = stack(thread);
        int depth = thread.frameCount();
        while (!stack.isEmpty() && stack.peek().depth >= depth) {
            stack.pop();  // left by an exception without an exit event
        }
        if (ev.method().declaringType().name().equals(DATABASE)) {
            for (Frame f : stack) {
                if (f.call != null) {
                    f.call.put("database", true);
                }
            }
            return;
        }
        Method m = ev.method();
        String calleeFile = fileOf.get(m.declaringType());
        String callerFile = null;
        if (depth > 1) {
            Location caller = thread.frame(1).location();
            callerFile = legacyFile(caller.declaringType());
        }
        Map<String, Object> call = null;
        if (recordable(m) && calleeFile != null && !calleeFile.equals(callerFile)) {
            Frame parent = null;
            for (Frame f : stack) {
                if (f.call != null) {
                    parent = f;
                    break;
                }
            }
            call = new LinkedHashMap<>();
            call.put("id", nextId++);
            call.put("parent", parent == null ? null : parent.call.get("id"));
            call.put("case", parent == null ? cases++ : parent.call.get("case"));
            call.put("file", calleeFile);
            call.put("caller", callerFile);
            call.put("function", m.name());
            StackFrame frame = thread.frame(0);
            List<Object> args = new ArrayList<>();
            boolean hasState = false;
            for (Value v : frame.getArgumentValues()) {
                Object enc = encode(v, thread);
                hasState |= enc instanceof Map<?, ?> map && map.containsKey("__state__");
                args.add(enc);
            }
            call.put("args", args);
            if (hasState) {
                Map<String, Object> state = new LinkedHashMap<>();
                state.put("before", snapshot(call.get("id") + "-before.db"));
                call.put("state", state);
            }
            calls.add(call);
        }
        stack.push(new Frame(depth, call));
    }

    private void exited(MethodExitEvent ev) throws Exception {
        ThreadReference thread = ev.thread();
        Deque<Frame> stack = stack(thread);
        int depth = thread.frameCount();
        while (!stack.isEmpty() && stack.peek().depth > depth) {
            stack.pop();
        }
        if (stack.isEmpty() || stack.peek().depth != depth) {
            return;
        }
        Frame frame = stack.pop();
        if (frame.call == null) {
            return;
        }
        Map<String, Object> outcome = new LinkedHashMap<>();
        if (frame.raised != null) {
            outcome.put("raised", frame.raised);
        } else {
            Value rv = ev.returnValue();
            outcome.put("result", rv instanceof VoidValue ? null : encode(rv, thread));
        }
        frame.call.put("outcome", outcome);
        @SuppressWarnings("unchecked")
        Map<String, Object> state = (Map<String, Object>) frame.call.get("state");
        if (state != null) {
            state.put("after", snapshot(frame.call.get("id") + "-after.db"));
        }
        if (frame.call.get("parent") == null) {
            collectConstants(thread);
        }
    }

    private void thrown(ExceptionEvent ev) throws Exception {
        ThreadReference thread = ev.thread();
        Deque<Frame> stack = stacks.get(thread);
        if (stack == null || stack.isEmpty()) {
            return;
        }
        int count = thread.frameCount();
        int catcherDepth = 0;
        Location catchAt = ev.catchLocation();
        if (catchAt != null) {
            for (int i = 0; i < count; i++) {
                if (thread.frame(i).location().method().equals(catchAt.method())) {
                    catcherDepth = count - i;
                    break;
                }
            }
        }
        String type = ev.exception().referenceType().name();
        type = type.substring(type.lastIndexOf('.') + 1);
        for (Frame f : stack) {
            if (f.depth > catcherDepth && f.depth <= count && f.raised == null) {
                f.raised = type;
            }
        }
    }

    /** Static constants of every legacy class loaded so far, read once each, after a whole case has run. */
    private void collectConstants(ThreadReference thread) throws Exception {
        for (Map.Entry<ReferenceType, String> entry : fileOf.entrySet()) {
            ReferenceType rt = entry.getKey();
            Map<String, Object> values = constants.computeIfAbsent(entry.getValue(), k -> new LinkedHashMap<>());
            if (!rt.isInitialized()) {
                continue;
            }
            for (Field field : rt.fields()) {
                if (!field.isStatic() || !field.isFinal() || field.isPrivate() || field.isSynthetic()
                        || values.containsKey(field.name())) {
                    continue;
                }
                values.put(field.name(), encode(rt.getValue(field), thread));
            }
        }
    }

    private Object encode(Value v, ThreadReference thread) throws Exception {
        if (v == null) {
            return null;
        }
        if (v instanceof BooleanValue b) {
            return b.value();
        }
        if (v instanceof IntegerValue i) {
            return i.value();
        }
        if (v instanceof LongValue l) {
            return l.value();
        }
        if (v instanceof ShortValue s) {
            return (int) s.value();
        }
        if (v instanceof ByteValue b) {
            return (int) b.value();
        }
        if (v instanceof CharValue c) {
            return String.valueOf(c.value());
        }
        if (v instanceof DoubleValue || v instanceof FloatValue) {
            double d = v instanceof DoubleValue dv ? dv.value() : ((FloatValue) v).value();
            Map<String, Object> tagged = new LinkedHashMap<>();
            tagged.put("__float__", String.valueOf(d));
            return tagged;
        }
        if (v instanceof StringReference s) {
            return s.value();
        }
        if (v instanceof ObjectReference obj) {
            Value encoded = invokeCodec(obj, thread);
            return Json.parse(((StringReference) encoded).value());
        }
        return null;
    }

    private Value invokeCodec(ObjectReference obj, ThreadReference thread) throws Exception {
        exceptionRequest.disable();  // the codec's own work must not raise events while we wait for it
        try {
            if (codecType == null) {
                loadCodec(obj, thread);
            }
            return codecType.invokeMethod(thread, codecEncode, List.of(obj), ClassType.INVOKE_SINGLE_THREADED);
        } finally {
            exceptionRequest.enable();
        }
    }

    private void loadCodec(ObjectReference anyObject, ThreadReference thread) throws Exception {
        List<ReferenceType> found = vm.classesByName(CODEC);
        if (found.isEmpty()) {
            ClassLoaderReference loader = null;
            for (ReferenceType rt : fileOf.keySet()) {
                loader = rt.classLoader();
                break;
            }
            ClassType classClass = (ClassType) vm.classesByName("java.lang.Class").get(0);
            Method forName = classClass.concreteMethodByName(
                    "forName", "(Ljava/lang/String;ZLjava/lang/ClassLoader;)Ljava/lang/Class;");
            Value cls = classClass.invokeMethod(thread, forName,
                    List.of(vm.mirrorOf(CODEC), vm.mirrorOf(true), loader), ClassType.INVOKE_SINGLE_THREADED);
            codecType = (ClassType) ((ClassObjectReference) cls).reflectedType();
        } else {
            codecType = (ClassType) found.get(0);
        }
        codecEncode = codecType.concreteMethodByName("encode", "(Ljava/lang/Object;)Ljava/lang/String;");
    }

    private String snapshot(String name) throws IOException {
        Path target = snapshotDir.resolve(name);
        if (Files.exists(dbPath)) {
            Files.copy(dbPath, target, StandardCopyOption.REPLACE_EXISTING);
        }
        return target.toString();
    }

    private static String quote(String value) {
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
        }, "jdi-recorder-drain");
        t.setDaemon(true);
        t.start();
        return t;
    }
}
