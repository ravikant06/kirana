package com.kirana.config;

import java.util.Map;

import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import org.apache.kafka.clients.consumer.ConsumerRecord;
import org.apache.kafka.clients.consumer.Consumer;
import org.slf4j.MDC;
import org.springframework.kafka.listener.RecordInterceptor;
import org.springframework.stereotype.Component;
import org.springframework.web.servlet.HandlerInterceptor;
import org.springframework.web.servlet.HandlerMapping;

/**
 * K5: puts the order id into the log context (MDC key {@code orderId}, logged as {@code order.id}),
 * so every line about an order can be found by its id, next to the trace id:
 * <ul>
 *   <li>HTTP: requests to {@code /orders/{id}/...} ({@code POST /orders} sets it in OrderService
 *       once the new order has an id);</li>
 *   <li>Kafka: records on orders.v1 and payments.v1, which are keyed by order id. Spring Boot
 *       installs this RecordInterceptor bean in every listener container;</li>
 *   <li>the outbox relay sets it per row itself (OutboxRelay).</li>
 * </ul>
 * Always cleared afterwards: threads are pooled, and a stale id would mislabel the next request.
 */
@Component
public class OrderLogContext implements HandlerInterceptor, RecordInterceptor<Object, Object> {

    public static final String MDC_KEY = "orderId";

    // ---- HTTP
    @Override
    public boolean preHandle(HttpServletRequest request, HttpServletResponse response, Object handler) {
        if (request.getRequestURI().startsWith("/orders/")
                && request.getAttribute(HandlerMapping.URI_TEMPLATE_VARIABLES_ATTRIBUTE) instanceof Map<?, ?> vars
                && vars.get("id") instanceof String id) {
            MDC.put(MDC_KEY, id);
        }
        return true;
    }

    @Override
    public void afterCompletion(HttpServletRequest request, HttpServletResponse response, Object handler, Exception ex) {
        MDC.remove(MDC_KEY);
    }

    // ---- Kafka
    @Override
    public ConsumerRecord<Object, Object> intercept(ConsumerRecord<Object, Object> record, Consumer<Object, Object> consumer) {
        String topic = record.topic();
        if (topic.startsWith("orders.v1") || topic.startsWith("payments.v1")) {   // and their -dlt
            MDC.put(MDC_KEY, String.valueOf(record.key()));
        }
        return record;
    }

    @Override
    public void afterRecord(ConsumerRecord<Object, Object> record, Consumer<Object, Object> consumer) {
        MDC.remove(MDC_KEY);
    }
}
