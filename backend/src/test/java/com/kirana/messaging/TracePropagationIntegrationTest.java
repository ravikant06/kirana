package com.kirana.messaging;

import static org.assertj.core.api.Assertions.assertThat;

import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.List;
import java.util.Map;

import com.kirana.KafkaContainerConfig;
import com.kirana.PostgresContainerConfig;
import com.kirana.RedisContainerConfig;
import com.kirana.dto.ProductRequest;
import com.kirana.dto.UserRequest;
import com.kirana.service.CartService;
import com.kirana.service.InventoryService;
import com.kirana.service.OrderService;
import com.kirana.service.ProductService;
import com.kirana.service.UserService;
import io.micrometer.tracing.Span;
import io.micrometer.tracing.Tracer;
import io.minio.MinioClient;
import org.apache.kafka.clients.consumer.ConsumerConfig;
import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.apache.kafka.clients.consumer.KafkaConsumer;
import org.apache.kafka.common.header.Header;
import org.apache.kafka.common.serialization.StringDeserializer;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.micrometer.tracing.test.autoconfigure.AutoConfigureTracing;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.context.annotation.Import;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.kafka.core.KafkaAdmin;
import org.springframework.test.context.bean.override.mockito.MockitoBean;

/**
 * K5: the trace of the request that placed an order survives the outbox. The row stores the
 * request's traceparent; the relay sends inside that trace, so the Kafka record's traceparent
 * header has the same trace id (with a new span id: the send is a child of the request).
 */
@SpringBootTest(properties = {"kirana.kafka.enabled=true", "kirana.outbox.relay-enabled=false",
        "kirana.payment.jobs-enabled=false"})
@AutoConfigureTracing
@Import({PostgresContainerConfig.class, RedisContainerConfig.class, KafkaContainerConfig.class})
class TracePropagationIntegrationTest {

    @MockitoBean MinioClient minio;

    @Autowired Tracer tracer;
    @Autowired OrderService orders;
    @Autowired UserService users;
    @Autowired ProductService products;
    @Autowired InventoryService inventory;
    @Autowired CartService carts;
    @Autowired OutboxRelay relay;
    @Autowired JdbcTemplate jdbc;
    @Autowired KafkaAdmin admin;

    @Test
    void anOrderEventCarriesThePlacingRequestsTraceIdThroughTheOutboxToKafka() {
        long user = users.create(new UserRequest("Trace", "trace-" + System.nanoTime() + "@t.com")).id();
        long tea = products.create(new ProductRequest("Traced tea", null, "10")).id();
        inventory.set(tea, 5);
        carts.add(user, tea, 1);

        // Stands in for the HTTP request's span (Spring creates one per request in the app).
        Span request = tracer.nextSpan().name("POST /orders").start();
        long orderId;
        try (Tracer.SpanInScope ignored = tracer.withSpan(request)) {
            orderId = orders.place(user).id();
        } finally {
            request.end();
        }
        String traceId = request.context().traceId();

        String stored = jdbc.queryForObject(
                "SELECT traceparent FROM outbox WHERE topic = 'orders.v1' AND message_key = ? AND event_type = 'OrderPlaced'",
                String.class, Long.toString(orderId));
        assertThat(stored).isEqualTo("00-" + traceId + "-" + request.context().spanId() + "-01");

        while (relay.publishBatch() > 0) {
            // drain everything waiting, including other tests' events
        }

        String header = traceparentOf(Long.toString(orderId));
        assertThat(header).as("traceparent header on the Kafka record").startsWith("00-" + traceId + "-");
        assertThat(header).doesNotContain(request.context().spanId());   // the send's own (child) span
    }

    @Test
    void anEventWrittenOutsideAnyTraceHasNoStoredTraceparent() {
        long tea = products.create(new ProductRequest("Untraced tea", null, "10")).id();  // catalog.v1, no span
        String stored = jdbc.queryForObject(
                "SELECT traceparent FROM outbox WHERE topic = 'catalog.v1' AND message_key = ? ORDER BY id DESC LIMIT 1",
                String.class, Long.toString(tea));
        assertThat(stored).isNull();
    }

    /** Reads orders.v1 from the beginning; the traceparent header of the record with this key. */
    private String traceparentOf(String key) {
        Map<String, Object> config = Map.of(
                ConsumerConfig.BOOTSTRAP_SERVERS_CONFIG, admin.getConfigurationProperties().get("bootstrap.servers"),
                ConsumerConfig.GROUP_ID_CONFIG, "trace-test-" + System.nanoTime(),
                ConsumerConfig.AUTO_OFFSET_RESET_CONFIG, "earliest",
                ConsumerConfig.KEY_DESERIALIZER_CLASS_CONFIG, StringDeserializer.class,
                ConsumerConfig.VALUE_DESERIALIZER_CLASS_CONFIG, StringDeserializer.class);
        try (KafkaConsumer<String, String> consumer = new KafkaConsumer<>(config)) {
            consumer.subscribe(List.of(Topics.ORDERS));
            long deadline = System.currentTimeMillis() + 15_000;
            while (System.currentTimeMillis() < deadline) {
                for (ConsumerRecord<String, String> r : consumer.poll(Duration.ofMillis(500))) {
                    Header h = r.headers().lastHeader("traceparent");
                    if (key.equals(r.key()) && h != null) {
                        return new String(h.value(), StandardCharsets.UTF_8);
                    }
                }
            }
        }
        return null;
    }
}
