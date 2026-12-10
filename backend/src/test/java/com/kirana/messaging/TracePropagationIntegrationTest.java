package com.kirana.messaging;

import static org.assertj.core.api.Assertions.assertThat;

import java.net.InetSocketAddress;
import java.net.URI;
import java.net.http.HttpClient;
import java.net.http.HttpRequest;
import java.net.http.HttpResponse;
import java.nio.charset.StandardCharsets;
import java.time.Duration;
import java.util.Collection;
import java.util.List;
import java.util.Map;
import java.util.concurrent.CopyOnWriteArrayList;
import java.util.concurrent.atomic.AtomicReference;

import com.kirana.KafkaContainerConfig;
import com.kirana.PostgresContainerConfig;
import com.kirana.RedisContainerConfig;
import com.kirana.config.TracedHttpClients;
import com.kirana.dto.ProductRequest;
import com.kirana.dto.UserRequest;
import com.kirana.service.CartService;
import com.kirana.service.InventoryService;
import com.kirana.service.OrderService;
import com.kirana.service.ProductService;
import com.kirana.service.UserService;
import com.sun.net.httpserver.HttpServer;
import io.micrometer.tracing.Span;
import io.micrometer.tracing.Tracer;
import io.minio.MinioClient;
import io.opentelemetry.sdk.common.CompletableResultCode;
import io.opentelemetry.sdk.trace.SdkTracerProvider;
import io.opentelemetry.sdk.trace.data.SpanData;
import io.opentelemetry.sdk.trace.export.SpanExporter;
import org.apache.kafka.clients.consumer.ConsumerConfig;
import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.apache.kafka.clients.consumer.KafkaConsumer;
import org.apache.kafka.common.header.Header;
import org.apache.kafka.common.serialization.StringDeserializer;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.micrometer.tracing.test.autoconfigure.AutoConfigureTracing;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.context.TestConfiguration;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Import;
import org.springframework.jdbc.core.JdbcTemplate;
import org.springframework.kafka.core.KafkaAdmin;
import org.springframework.test.context.bean.override.mockito.MockitoBean;

/**
 * K5: the trace of the request that placed an order survives the outbox. The row stores the
 * request's traceparent; the relay sends inside that trace, so the Kafka record's traceparent
 * header has the same trace id (with a new span id: the send is a child of the request).
 *
 * K8: outgoing HTTP (payment gateway, warehouse) carries the trace too, and SQL becomes a child
 * span of the work it belongs to, while SQL outside any work is not traced (TracingConfig).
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
    @Autowired TracedHttpClients traced;
    @Autowired SdkTracerProvider tracerProvider;
    @Autowired CollectingExporter exported;

    /** Collects finished spans in memory instead of sending them to a collector. */
    @TestConfiguration
    static class Spans {
        @Bean
        CollectingExporter collectingExporter() {
            return new CollectingExporter();
        }
    }

    static class CollectingExporter implements SpanExporter {
        final List<SpanData> spans = new CopyOnWriteArrayList<>();

        @Override
        public CompletableResultCode export(Collection<SpanData> batch) {
            spans.addAll(batch);
            return CompletableResultCode.ofSuccess();
        }

        @Override
        public CompletableResultCode flush() {
            return CompletableResultCode.ofSuccess();
        }

        @Override
        public CompletableResultCode shutdown() {
            return CompletableResultCode.ofSuccess();
        }
    }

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

    @Test
    void anOutgoingHttpCallSendsTheTraceparentOfTheCurrentTrace() throws Exception {
        AtomicReference<String> received = new AtomicReference<>();
        HttpServer server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/v1/shipments", exchange -> {
            received.set(exchange.getRequestHeaders().getFirst("traceparent"));
            exchange.sendResponseHeaders(200, -1);
            exchange.close();
        });
        server.start();
        HttpClient http = traced.wrap(HttpClient.newHttpClient());   // what WarehouseClient uses
        Span request = tracer.nextSpan().name("kafka consume").start();
        try (Tracer.SpanInScope ignored = tracer.withSpan(request)) {
            http.send(HttpRequest.newBuilder(URI.create("http://127.0.0.1:" + server.getAddress().getPort()
                    + "/v1/shipments")).POST(HttpRequest.BodyPublishers.noBody()).build(), HttpResponse.BodyHandlers.discarding());
        } finally {
            request.end();
            server.stop(0);
        }
        assertThat(received.get()).as("traceparent the warehouse received")
                .startsWith("00-" + request.context().traceId() + "-")
                .doesNotContain(request.context().spanId());          // the call's own (child) span
        tracerProvider.forceFlush().join(5, java.util.concurrent.TimeUnit.SECONDS);
        assertThat(exported.spans).as("the call's span names the host it called")
                .anyMatch(s -> s.getName().equals("HTTP POST 127.0.0.1")
                        && "127.0.0.1".equals(s.getAttributes().asMap().entrySet().stream()
                                .filter(e -> e.getKey().getKey().equals("server.address")).map(e -> String.valueOf(e.getValue()))
                                .findFirst().orElse(null)));
    }

    @Test
    void aDependencyAnswering5xxIsAnErrorSpan() throws Exception {
        HttpServer server = HttpServer.create(new InetSocketAddress("127.0.0.1", 0), 0);
        server.createContext("/v1/orders", exchange -> {
            exchange.sendResponseHeaders(503, -1);
            exchange.close();
        });
        server.start();
        HttpClient http = traced.wrap(HttpClient.newHttpClient());
        Span request = tracer.nextSpan().name("POST /orders").start();
        try (Tracer.SpanInScope ignored = tracer.withSpan(request)) {
            http.send(HttpRequest.newBuilder(URI.create("http://127.0.0.1:" + server.getAddress().getPort() + "/v1/orders"))
                    .POST(HttpRequest.BodyPublishers.noBody()).build(), HttpResponse.BodyHandlers.discarding());
        } finally {
            request.end();
            server.stop(0);
        }
        tracerProvider.forceFlush().join(5, java.util.concurrent.TimeUnit.SECONDS);
        assertThat(exported.spans).as("the 503 call's span is marked error")
                .anyMatch(s -> s.getTraceId().equals(request.context().traceId()) && s.getName().startsWith("HTTP POST")
                        && s.getStatus().getStatusCode() == io.opentelemetry.api.trace.StatusCode.ERROR);
    }

    @Test
    void sqlInsideATraceIsAChildSpanAndSqlOutsideIsNotTraced() {
        Span request = tracer.nextSpan().name("GET /products").start();
        try (Tracer.SpanInScope ignored = tracer.withSpan(request)) {
            jdbc.queryForObject("SELECT 41 + 1", Integer.class);
        } finally {
            request.end();
        }
        jdbc.queryForObject("SELECT 40 + 2", Integer.class);           // no trace around it
        tracerProvider.forceFlush().join(5, java.util.concurrent.TimeUnit.SECONDS);

        List<SpanData> children = exported.spans.stream()
                .filter(s -> s.getTraceId().equals(request.context().traceId()))
                .filter(s -> s.getParentSpanId().equals(request.context().spanId()))
                .toList();
        assertThat(children).as("connection and query spans under the request").isNotEmpty();
        assertThat(exported.spans).as("no span carries the untraced statement")
                .noneMatch(s -> s.getAttributes().asMap().values().stream().anyMatch(v -> String.valueOf(v).contains("40 + 2")));
        assertThat(exported.spans).as("the traced statement is recorded")
                .anyMatch(s -> s.getAttributes().asMap().values().stream().anyMatch(v -> String.valueOf(v).contains("41 + 1")));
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
