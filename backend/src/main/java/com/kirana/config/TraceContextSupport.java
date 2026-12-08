package com.kirana.config;

import java.util.HashMap;
import java.util.Map;

import io.micrometer.tracing.Span;
import io.micrometer.tracing.TraceContext;
import io.micrometer.tracing.Tracer;
import io.micrometer.tracing.propagation.Propagator;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.stereotype.Component;

/**
 * K5: carries a trace across a gap that no library can see: the outbox. The request that writes
 * an outbox row ends long before the relay sends it, on another thread, often in another pod.
 * So the row stores the request's trace as a W3C {@code traceparent} string
 * ("00-<trace id>-<span id>-01"), and the relay starts its send span as a child of it. Kafka's
 * own instrumentation then puts that trace into the record's headers, and the consumer continues it.
 *
 * <p>Without tracing (most tests), both methods are no-ops.
 */
@Component
public class TraceContextSupport {

    private static final String TRACEPARENT = "traceparent";

    private final ObjectProvider<Tracer> tracer;
    private final ObjectProvider<Propagator> propagator;

    public TraceContextSupport(ObjectProvider<Tracer> tracer, ObjectProvider<Propagator> propagator) {
        this.tracer = tracer;
        this.propagator = propagator;
    }

    /** The current trace as a traceparent string, or null if there is none. */
    public String currentTraceparent() {
        Tracer t = tracer.getIfAvailable();
        Propagator p = propagator.getIfAvailable();
        if (t == null || p == null) {
            return null;
        }
        TraceContext context = t.currentTraceContext().context();
        if (context == null) {
            return null;
        }
        Map<String, String> carrier = new HashMap<>();
        p.inject(context, carrier, Map::put);
        return carrier.get(TRACEPARENT);
    }

    /**
     * Starts a span that continues the given traceparent (or a new trace if it is null) and makes
     * it current. Close the returned scope when done: it ends the span.
     */
    public Scope continueTrace(String traceparent, String spanName) {
        Tracer t = tracer.getIfAvailable();
        Propagator p = propagator.getIfAvailable();
        if (t == null || p == null) {
            return () -> { };
        }
        Span.Builder builder = traceparent == null
                ? t.spanBuilder()
                : p.extract(Map.of(TRACEPARENT, traceparent), Map::get);
        Span span = builder.name(spanName).start();
        Tracer.SpanInScope inScope = t.withSpan(span);
        return () -> {
            inScope.close();
            span.end();
        };
    }

    /** A try-with-resources scope that doesn't throw. */
    public interface Scope extends AutoCloseable {
        @Override
        void close();
    }
}
