package com.kirana.config;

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
}
