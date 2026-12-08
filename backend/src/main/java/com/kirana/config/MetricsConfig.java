package com.kirana.config;

import com.kirana.resilience.Resilience;
import io.github.resilience4j.micrometer.tagged.TaggedBulkheadMetrics;
import io.github.resilience4j.micrometer.tagged.TaggedCircuitBreakerMetrics;
import io.github.resilience4j.micrometer.tagged.TaggedRetryMetrics;
import io.micrometer.core.instrument.Gauge;
import io.micrometer.core.instrument.binder.MeterBinder;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.jdbc.core.JdbcTemplate;

/**
 * K7: Kirana's own metrics, next to what Spring Boot publishes by itself (HTTP requests with a
 * latency histogram, JVM memory and GC, Hikari connection pool, Kafka listeners, Tomcat threads).
 * All served at /actuator/prometheus on the management port.
 *
 * <ul>
 *   <li>{@code resilience4j_circuitbreaker_state{name, state}}: 1 for the breaker's current state
 *       (closed / open / half_open), plus call counts; the same for retries and bulkheads.</li>
 *   <li>{@code kirana_outbox_waiting} and {@code kirana_outbox_oldest_waiting_seconds}: events not
 *       yet sent to Kafka. Rising = the relay is stopped or Kafka is unreachable.</li>
 *   <li>{@code kirana_cache_requests_total{result}}: counted in CacheAside.</li>
 * </ul>
 * Kafka consumer lag comes from kafka-exporter (D91), not from here: it must keep reporting when
 * the consumer is the thing that is down.
 */
@Configuration
public class MetricsConfig {

    @Bean
    MeterBinder resilienceMetrics(Resilience resilience) {
        return registry -> {
            TaggedCircuitBreakerMetrics.ofCircuitBreakerRegistry(resilience.circuitBreakers()).bindTo(registry);
            TaggedRetryMetrics.ofRetryRegistry(resilience.retries()).bindTo(registry);
            TaggedBulkheadMetrics.ofBulkheadRegistry(resilience.bulkheads()).bindTo(registry);
        };
    }

    /**
     * Only where the relay runs (backend-worker, or the Mac process): the backlog is one number for
     * the whole database, and web pods reporting it too would only duplicate it per pod. The query
     * reads unpublished rows only, through the partial index idx_outbox_unpublished: cheap at every
     * scrape, unlike the lab's OutboxStats (which also counts every published row).
     */
    @Bean
    @ConditionalOnProperty(name = "kirana.jobs.enabled", havingValue = "true", matchIfMissing = true)
    MeterBinder outboxMetrics(JdbcTemplate jdbc) {
        return registry -> {
            Gauge.builder("kirana.outbox.waiting", jdbc, j -> j.queryForObject(
                            "SELECT count(*) FROM outbox WHERE published_at IS NULL", Long.class))
                    .description("Outbox events not yet published to Kafka").register(registry);
            Gauge.builder("kirana.outbox.oldest.waiting", jdbc, j -> {
                        Double age = j.queryForObject("""
                                SELECT extract(epoch FROM now() - min(created_at))::float8
                                FROM outbox WHERE published_at IS NULL
                                """, Double.class);
                        return age == null ? 0 : age;
                    })
                    .baseUnit("seconds").description("Age of the oldest unpublished outbox event").register(registry);
        };
    }
}
