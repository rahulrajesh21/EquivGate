package com.equivgate.runtime;

import java.io.IOException;
import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Method;
import java.net.URISyntaxException;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.nio.file.Path;
import java.security.CodeSource;
import java.util.ArrayList;
import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.stream.Stream;

/** Generic batch entrypoint invoked by EquivGate's JavaMethodSystem adapter. */
public final class EquivGateRunner {
    private EquivGateRunner() {}

    public static void main(String[] args) throws Exception {
        if (args.length < 2) {
            System.err.println("Usage: EquivGateRunner <input_json_path> <output_json_path>");
            System.exit(2);
        }
        String inputJson = "-".equals(args[0])
                ? new String(System.in.readAllBytes(), StandardCharsets.UTF_8)
                : Files.readString(Path.of(args[0]), StandardCharsets.UTF_8);

        Map<String, Object> payload = Json.asMap(Json.parse(inputJson));
        String className = Json.asString(payload.get("class_name"));
        String methodName = Json.asString(payload.get("method_name"));
        String dbPath = Json.asString(payload.get("db_path"));
        Map<String, Object> rawParams = payload.containsKey("params") && payload.get("params") != null
                ? Json.asMap(payload.get("params"))
                : Map.of();
        Map<String, Object> params = Collections.unmodifiableMap(new LinkedHashMap<>(rawParams));
        List<Object> cases = Json.asList(payload.get("cases"));

        if (Boolean.TRUE.equals(payload.get("preload_legacy_classes"))) {
            preloadLegacyClasses();
        }
        Class<?> targetClass = Class.forName(className);
        Method targetMethod = resolveMethod(targetClass, methodName);

        List<Object> results = new ArrayList<>(cases.size());
        try (SqliteClient db = new SqliteClient(Path.of(dbPath))) {
            for (Object item : cases) {
                Map<String, Object> caseMap = Json.asMap(item);
                try {
                    Object obs = targetMethod.getParameterCount() == 3
                            ? targetMethod.invoke(null, caseMap, db, params)
                            : targetMethod.invoke(null, caseMap, db);
                    results.add(obs);
                } catch (InvocationTargetException ite) {
                    Throwable cause = ite.getCause() != null ? ite.getCause() : ite;
                    if (cause instanceof Exception e) {
                        throw e;
                    }
                    throw new RuntimeException(cause);
                }
            }
        }

        String outJson = Json.stringify(results);
        if ("-".equals(args[1])) {
            System.out.println(outJson);
        } else {
            Files.writeString(Path.of(args[1]), outJson, StandardCharsets.UTF_8);
        }
    }

    private static void preloadLegacyClasses() throws IOException, URISyntaxException {
        CodeSource cs = EquivGateRunner.class.getProtectionDomain().getCodeSource();
        if (cs == null) {
            return;
        }
        Path root = Path.of(cs.getLocation().toURI());
        if (!Files.isDirectory(root)) {
            return;
        }
        ClassLoader loader = EquivGateRunner.class.getClassLoader();
        try (Stream<Path> walk = Files.walk(root)) {
            walk.filter(p -> p.toString().endsWith(".class")).sorted().forEach(p -> {
                String rel = root.relativize(p).toString().replace('\\', '/');
                if (rel.startsWith("com/equivgate/runtime/")) {
                    return;
                }
                String clsName = rel.substring(0, rel.length() - ".class".length()).replace('/', '.');
                try {
                    Class.forName(clsName, false, loader);
                } catch (ClassNotFoundException | LinkageError ignored) {
                }
            });
        }
    }

    private static Method resolveMethod(Class<?> cls, String name) throws NoSuchMethodException {
        try {
            return cls.getMethod(name, Map.class, SqliteClient.class, Map.class);
        } catch (NoSuchMethodException ignored) {
            return cls.getMethod(name, Map.class, SqliteClient.class);
        }
    }
}
