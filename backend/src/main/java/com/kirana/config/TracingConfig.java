package com.kirana.config;

import io.micrometer.common.KeyValue;
import io.micrometer.java11.instrument.binder.jdk.HttpClientContext;
import io.micrometer.observation.ObservationFilter;
import io.micrometer.observation.ObservationPredicate;
import io.micrometer.tracing.Tracer;
import net.ttddyy.observation.tracing.DataSourceBaseContext;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.scheduling.support.ScheduledTaskObservationContext;

import com.kirana.messaging.OutboxRelay;

/**
 * K8: which work becomes a trace. Every span is exported to Tempo, so spans that answer no
 * question are cost and noise in every trace search (the RCA agent's included).
 */
@Configuration(proxyBeanMethods = false)
public class TracingConfig {

    /**
     * Not traced: the outbox relay's poll. It runs every 500 ms and almost always finds nothing:
     * ~170,000 empty traces a day. The events it does send are still traced: each one continues
     * the trace of the request that wrote it (TraceContextSupport.continueTrace).
     */
    @Bean
    ObservationPredicate skipOutboxRelayPoll() {
        return (name, context) -> !(context instanceof ScheduledTaskObservationContext task
                && OutboxRelay.class.isAssignableFrom(task.getTargetClass()));
    }

    /**
     * Not traced: SQL outside any request, job or message, e.g. the outbox gauges Prometheus reads
     * every 15 s (MetricsConfig) or the relay's poll above. Each would be a one-span trace.
     * SQL inside a traced piece of work is kept: it is a child span there.
     */
    @Bean
    ObservationPredicate skipSqlWithoutParent(ObjectProvider<Tracer> tracer) {
        return (name, context) -> !(context instanceof DataSourceBaseContext)
                || tracer.getIfAvailable() == null
                || tracer.getObject().currentSpan() != null;
    }

    /**
     * K10: a call to a dependency that answers 5xx returned normally (no exception inside the
     * observed call; our code throws later), so its span wasn't marked error and TraceQL
     * `status = error` missed a failing payment gateway. OpenTelemetry's convention: a client span
     * with a 5xx response is an error. Filters run when the observation stops, before the tracing
     * handler ends the span; the handler marks a span ERROR for a key named "error" (setting the
     * context's error alone does nothing at stop time). High cardinality: on the span only, not a
     * new metric tag (Prometheus needs the same tag keys on every series of a meter).
     */
    @Bean
    ObservationFilter markDependency5xxAsError() {
        return context -> {
            if (context instanceof HttpClientContext c && c.getError() == null && c.getResponse() != null
                    && c.getResponse().statusCode() >= 500) {
                c.addHighCardinalityKeyValue(KeyValue.of("error",
                        c.getResponse().request().uri().getHost() + " answered " + c.getResponse().statusCode()));
            }
            return context;
        };
    }
}
