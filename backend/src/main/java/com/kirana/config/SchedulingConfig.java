package com.kirana.config;

import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.context.annotation.Configuration;
import org.springframework.scheduling.annotation.EnableScheduling;

/**
 * Turns on @Scheduled: the 8 background jobs (outbox relay, payment and refund jobs, cleanups).
 *
 * <p>Stage 11, B5 (D79): {@code kirana.jobs.enabled=false} (env {@code KIRANA_JOBS_ENABLED=false})
 * leaves scheduling off, so the beans exist but no job ever runs. The {@code backend-web} pods,
 * which scale to N, set it; the single {@code backend-worker} pod keeps the default (on). On the
 * Mac nothing is set, so one process runs everything, as before.
 */
@Configuration
@EnableScheduling
@ConditionalOnProperty(name = "kirana.jobs.enabled", havingValue = "true", matchIfMissing = true)
public class SchedulingConfig {
}
