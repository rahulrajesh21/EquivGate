package com.equivgate.runtime;

import java.lang.reflect.Array;
import java.math.BigDecimal;
import java.math.BigInteger;
import java.util.ArrayList;
import java.util.Collection;
import java.util.List;
import java.util.Map;

/**
 * Encodes a legacy value as the module checks' tagged JSON, so a recorded Java call can be compared with a
 * Python one: BigDecimal keeps its scale ({"__decimal__": "1.50"}), maps become {"__dict__": [[k, v], ...]},
 * a state handle becomes {"__state__": "SqliteClient"} and anything else {"__opaque__": "TypeName"}.
 * JdiCallRecorder invokes {@link #encode(Object)} inside the legacy JVM while a call is suspended.
 */
public final class CallCodec {
    private static final int MAX_DEPTH = 24;

    private CallCodec() {}

    public static String encode(Object value) {
        StringBuilder sb = new StringBuilder();
        write(value, sb, 0);
        return sb.toString();
    }

    private static void write(Object value, StringBuilder sb, int depth) {
        if (depth > MAX_DEPTH) {
            opaque("nested too deeply", sb);
        } else if (value == null) {
            sb.append("null");
        } else if (value instanceof Boolean b) {
            sb.append(b ? "true" : "false");
        } else if (value instanceof Integer || value instanceof Long || value instanceof Short
                || value instanceof Byte || value instanceof BigInteger) {
            sb.append(value);
        } else if (value instanceof BigDecimal bd) {
            sb.append("{\"__decimal__\":");
            string(bd.toString(), sb);
            sb.append('}');
        } else if (value instanceof Double || value instanceof Float) {
            sb.append("{\"__float__\":");
            string(String.valueOf(((Number) value).doubleValue()), sb);
            sb.append('}');
        } else if (value instanceof CharSequence || value instanceof Character) {
            string(value.toString(), sb);
        } else if (value instanceof SqliteClient) {
            sb.append("{\"__state__\":\"SqliteClient\"}");
        } else if (value instanceof Map<?, ?> map) {
            List<Map.Entry<?, ?>> entries = new ArrayList<>(map.entrySet());
            entries.sort((a, b) -> String.valueOf(a.getKey()).compareTo(String.valueOf(b.getKey())));
            sb.append("{\"__dict__\":[");
            boolean first = true;
            for (Map.Entry<?, ?> entry : entries) {
                if (!first) {
                    sb.append(',');
                }
                first = false;
                sb.append('[');
                string(String.valueOf(entry.getKey()), sb);
                sb.append(',');
                write(entry.getValue(), sb, depth + 1);
                sb.append(']');
            }
            sb.append("]}");
        } else if (value instanceof Collection<?> items) {
            sb.append('[');
            boolean first = true;
            for (Object item : items) {
                if (!first) {
                    sb.append(',');
                }
                first = false;
                write(item, sb, depth + 1);
            }
            sb.append(']');
        } else if (value.getClass().isArray()) {
            sb.append('[');
            int n = Array.getLength(value);
            for (int i = 0; i < n; i++) {
                if (i > 0) {
                    sb.append(',');
                }
                write(Array.get(value, i), sb, depth + 1);
            }
            sb.append(']');
        } else if (value instanceof Enum<?> e) {
            string(e.name(), sb);
        } else {
            opaque(value.getClass().getSimpleName(), sb);
        }
    }

    private static void opaque(String type, StringBuilder sb) {
        sb.append("{\"__opaque__\":");
        string(type, sb);
        sb.append('}');
    }

    private static void string(String s, StringBuilder sb) {
        sb.append('"');
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            switch (c) {
                case '"' -> sb.append("\\\"");
                case '\\' -> sb.append("\\\\");
                case '\n' -> sb.append("\\n");
                case '\r' -> sb.append("\\r");
                case '\t' -> sb.append("\\t");
                default -> {
                    if (c < 0x20) {
                        sb.append(String.format("\\u%04x", (int) c));
                    } else {
                        sb.append(c);
                    }
                }
            }
        }
        sb.append('"');
    }
}
