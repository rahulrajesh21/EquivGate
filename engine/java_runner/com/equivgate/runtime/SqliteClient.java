package com.equivgate.runtime;

import java.io.BufferedReader;
import java.io.BufferedWriter;
import java.io.IOException;
import java.io.InputStreamReader;
import java.io.OutputStreamWriter;
import java.math.BigDecimal;
import java.nio.charset.StandardCharsets;
import java.nio.file.Path;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;

/** Persistent sqlite3 CLI session for EquivGate Java legacy engines (zero external JDBC jars). */
public final class SqliteClient implements AutoCloseable {
    private final Process proc;
    private final BufferedWriter stdin;
    private final BufferedReader stdout;
    private final StringBuilder stderrBuf = new StringBuilder();
    private final Thread stderrReader;
    private long seq = 0;
    private boolean closed = false;

    public SqliteClient(Path dbPath) throws IOException {
        ProcessBuilder pb = new ProcessBuilder("sqlite3", "-bail", dbPath.toAbsolutePath().toString());
        this.proc = pb.start();
        this.stdin = new BufferedWriter(new OutputStreamWriter(proc.getOutputStream(), StandardCharsets.UTF_8));
        this.stdout = new BufferedReader(new InputStreamReader(proc.getInputStream(), StandardCharsets.UTF_8));
        this.stderrReader = new Thread(() -> {
            try (BufferedReader err = new BufferedReader(new InputStreamReader(proc.getErrorStream(), StandardCharsets.UTF_8))) {
                String line;
                while ((line = err.readLine()) != null) {
                    synchronized (stderrBuf) {
                        stderrBuf.append(line).append('\n');
                    }
                }
            } catch (IOException ignored) {
            }
        }, "sqlite3-stderr");
        this.stderrReader.setDaemon(true);
        this.stderrReader.start();
        sendRaw(".bail on\n.headers off\n");
    }

    public List<Map<String, Object>> query(String sql, Object... args) {
        String rendered = bind(sql, args);
        String out = runStatement(rendered, true);
        if (out.isEmpty()) {
            return List.of();
        }
        List<Object> raw = Json.asList(Json.parse(out));
        List<Map<String, Object>> rows = new ArrayList<>(raw.size());
        for (Object item : raw) {
            rows.add(Json.asMap(item));
        }
        return rows;
    }

    public Map<String, Object> queryOne(String sql, Object... args) {
        List<Map<String, Object>> rows = query(sql, args);
        return rows.isEmpty() ? null : rows.get(0);
    }

    public void execute(String sql, Object... args) {
        String rendered = bind(sql, args);
        runStatement(rendered, false);
    }

    private void sendRaw(String text) throws IOException {
        stdin.write(text);
        stdin.flush();
    }

    private synchronized String runStatement(String sql, boolean jsonMode) {
        if (closed) {
            throw new IllegalStateException("SqliteClient is closed");
        }
        String trimmed = sql.trim();
        if (!trimmed.endsWith(";")) {
            trimmed = trimmed + ";";
        }
        String sentinel = "__EQUIVGATE_SQL_DONE_" + (++seq) + "__";
        try {
            sendRaw((jsonMode ? ".mode json\n" : ".mode list\n")
                    + trimmed + "\n.headers off\n.mode list\nSELECT '" + sentinel + "';\n");
            StringBuilder out = new StringBuilder();
            while (true) {
                String line = stdout.readLine();
                if (line == null) {
                    int code = proc.waitFor();
                    stderrReader.join(1000);
                    String err;
                    synchronized (stderrBuf) {
                        err = stderrBuf.toString().trim();
                    }
                    throw new IllegalStateException("sqlite3 exited (" + code + "): " + (err.isEmpty() ? "unknown SQL error" : err));
                }
                if (line.equals(sentinel)) {
                    break;
                }
                out.append(line).append('\n');
            }
            return out.toString().trim();
        } catch (IOException | InterruptedException exc) {
            throw new RuntimeException("SQLite communication failed: " + exc.getMessage(), exc);
        }
    }

    static String bind(String sql, Object... args) {
        if (args == null || args.length == 0) {
            return sql;
        }
        StringBuilder sb = new StringBuilder(sql.length() + args.length * 16);
        int argIdx = 0;
        boolean inQuotes = false;
        for (int i = 0; i < sql.length(); i++) {
            char c = sql.charAt(i);
            if (c == '\'') {
                sb.append(c);
                if (inQuotes && i + 1 < sql.length() && sql.charAt(i + 1) == '\'') {
                    sb.append('\'');
                    i++;
                } else {
                    inQuotes = !inQuotes;
                }
            } else if (c == '?' && !inQuotes) {
                if (argIdx >= args.length) {
                    throw new IllegalArgumentException("Not enough SQL arguments for placeholders in: " + sql);
                }
                sb.append(toSqlLiteral(args[argIdx++]));
            } else {
                sb.append(c);
            }
        }
        if (argIdx != args.length) {
            throw new IllegalArgumentException("Too many SQL arguments (" + args.length + ", expected " + argIdx + ")");
        }
        return sb.toString();
    }

    private static String toSqlLiteral(Object value) {
        if (value == null) {
            return "NULL";
        }
        if (value instanceof Boolean b) {
            return b ? "1" : "0";
        }
        if (value instanceof Integer || value instanceof Long) {
            return value.toString();
        }
        if (value instanceof BigDecimal bd) {
            return bd.toPlainString();
        }
        if (value instanceof Number n) {
            return n.toString();
        }
        byte[] bytes = String.valueOf(value).getBytes(StandardCharsets.UTF_8);
        StringBuilder hex = new StringBuilder(bytes.length * 2 + 17);
        hex.append("CAST(X'");
        for (byte b : bytes) {
            hex.append(Character.forDigit((b >> 4) & 0xF, 16));
            hex.append(Character.forDigit(b & 0xF, 16));
        }
        hex.append("' AS TEXT)");
        return hex.toString();
    }

    @Override
    public void close() throws IOException {
        if (closed) {
            return;
        }
        closed = true;
        try {
            stdin.write(".quit\n");
            stdin.flush();
            stdin.close();
            int code = proc.waitFor();
            if (code != 0) {
                stderrReader.join(1000);
                String err;
                synchronized (stderrBuf) {
                    err = stderrBuf.toString().trim();
                }
                throw new IOException("sqlite3 exited with code " + code + ": " + err);
            }
        } catch (InterruptedException exc) {
            Thread.currentThread().interrupt();
            proc.destroyForcibly();
            throw new IOException("Interrupted waiting for sqlite3", exc);
        }
    }
}
