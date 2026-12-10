package com.kirana.config;

import java.net.http.HttpClient;
import java.net.http.HttpRequest;

import io.micrometer.core.instrument.MeterRegistry;
import io.micrometer.java11.instrument.binder.jdk.MicrometerHttpClient;
import io.micrometer.observation.ObservationRegistry;
import org.springframework.stereotype.Component;

/**
 * K8: wraps a java.net.http.HttpClient so every call is observed, like Spring's own RestClient
 * would be. Each call then
 * <ul>
 *   <li>is a child span ("http post", with the URL, status and duration) in the current trace,</li>
 *   <li>sends {@code traceparent}, so the payment gateway or warehouse can continue the trace,</li>
 *   <li>is counted in {@code http_client_requests_seconds} (Prometheus).</li>
 * </ul>
 * Before K8 the plain HttpClient did none of this: the trace stopped at our side of the call.
 */
@Component
public class TracedHttpClients {

    private final MeterRegistry meters;
    private final ObservationRegistry observations;

    public TracedHttpClients(MeterRegistry meters, ObservationRegistry observations) {
        this.meters = meters;
        this.observations = observations;
    }

    public HttpClient wrap(HttpClient client) {
        return MicrometerHttpClient.instrumentationBuilder(client, meters)
                .observationRegistry(observations)
                .uriMapper(TracedHttpClients::uriTemplate)
                .build();
    }

    /**
     * The metric's uri tag must be a template, not the real path: one series per order id would
     * grow Prometheus without limit. /v1/orders/order_7Kx/payments → /v1/orders/{id}/payments.
     */
    static String uriTemplate(HttpRequest request) {
        return request.uri().getPath().replaceAll("/(orders|payments|shipments)/[^/]+", "/$1/{id}");
    }
}
