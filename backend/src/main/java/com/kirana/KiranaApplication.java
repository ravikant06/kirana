package com.kirana;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.autoconfigure.SpringBootApplication;
import org.springframework.boot.context.properties.ConfigurationPropertiesScan;
import org.springframework.context.ConfigurableApplicationContext;
import sun.misc.Signal;

@SpringBootApplication
@ConfigurationPropertiesScan
public class KiranaApplication {

    public static void main(String[] args) {
        ConfigurableApplicationContext context = SpringApplication.run(KiranaApplication.class, args);
        exitCleanlyOnSigterm(context);
    }

    /**
     * K3: a deploy stops the old pod with SIGTERM. The JVM's own handler runs Spring's graceful
     * shutdown and then exits with 143 (128 + 15), so every normal deploy left the pod as
     * "Error, exit 143", the same as a crash. That is noise to anyone (or any agent) reading pod
     * status. Here SIGTERM closes Spring the same way (readiness off, in-flight requests finish,
     * Kafka consumers leave, jobs stop) and then exits 0: the pod ends "Completed". A crash still
     * exits non-zero. Installed after startup: a SIGTERM during startup keeps the default (143).
     */
    private static void exitCleanlyOnSigterm(ConfigurableApplicationContext context) {
        Signal.handle(new Signal("TERM"), signal -> System.exit(SpringApplication.exit(context)));
    }
}
