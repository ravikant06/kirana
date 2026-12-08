package com.kirana.config;

import static org.assertj.core.api.Assertions.assertThat;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.kirana.PostgresContainerConfig;
import com.kirana.RedisContainerConfig;
import io.minio.MinioClient;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.micrometer.metrics.test.autoconfigure.AutoConfigureMetrics;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.webmvc.test.autoconfigure.AutoConfigureMockMvc;
import org.springframework.context.annotation.Import;
import org.springframework.test.context.bean.override.mockito.MockitoBean;
import org.springframework.test.web.servlet.MockMvc;

/**
 * K7: /actuator/prometheus publishes what the dashboards and alerts query: the HTTP latency
 * histogram per endpoint, circuit breaker state, the outbox backlog, cache outcomes, the DB pool.
 */
@SpringBootTest(properties = {"kirana.kafka.enabled=false", "kirana.payment.jobs-enabled=false"})
@AutoConfigureMockMvc
@AutoConfigureMetrics
@Import({PostgresContainerConfig.class, RedisContainerConfig.class})
class MetricsIntegrationTest {

    @MockitoBean MinioClient minio;

    @Autowired MockMvc mvc;

    @Test
    void prometheusEndpointHasKiranasMetrics() throws Exception {
        mvc.perform(get("/products")).andExpect(status().isOk());   // one request, one cache read

        String body = mvc.perform(get("/actuator/prometheus")).andExpect(status().isOk())
                .andReturn().getResponse().getContentAsString();

        assertThat(body)
                // RED per endpoint, as a histogram (p95 across pods), tagged with the app's name
                .contains("http_server_requests_seconds_bucket{")
                .contains("uri=\"/products\"")
                .contains("application=\"kirana-backend\"")
                // resilience: one series per breaker and state, 1 for the current one
                .contains("resilience4j_circuitbreaker_state{")
                .contains("name=\"payment-mock\"")
                // outbox backlog (this context runs the jobs' beans, like backend-worker)
                .contains("kirana_outbox_waiting")
                .contains("kirana_outbox_oldest_waiting_seconds")
                // cache-aside outcomes and the database pool
                .contains("kirana_cache_requests_total{")
                .contains("hikaricp_connections_active");
    }
}
