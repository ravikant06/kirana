# Kirana backend image (Stage 10, A2).
#
# Build:  docker build -t kirana-backend:dev backend/
# Run:    see docs/stage-10.md, A2.
#
# Three stages. Only the last one becomes the image; the first two are thrown away, so
# Maven, the JDK and the source code never ship.

# ---- 1. build: compile and package the jar with Maven ----------------------------------
# --platform=$BUILDPLATFORM (K3): run on the builder's own CPU even when building for another.
# A jar is the same bytes on amd64 and arm64, so Maven runs once, never under emulation.
FROM --platform=$BUILDPLATFORM maven:3.9-eclipse-temurin-21 AS build
WORKDIR /src

# The pom first, on its own: dependencies change far less often than code. If only Java files
# change, Docker reuses this layer and doesn't re-resolve the project.
COPY pom.xml .
# The cache mount keeps downloaded jars (~/.m2) between builds, outside the image.
RUN --mount=type=cache,target=/root/.m2 mvn -q -B dependency:go-offline

COPY src ./src
# Tests are skipped here: they start Postgres, Redis and Kafka with Testcontainers, which needs a
# Docker daemon that a build step doesn't have. Run them on the Mac with `mvn test`.
RUN --mount=type=cache,target=/root/.m2 mvn -q -B -DskipTests package \
    && cp target/kirana-backend-*.jar /src/application.jar

# ---- 2. extract: split the fat jar into layers ----------------------------------------
# A Spring Boot jar holds ~100 MB of libraries and a few hundred KB of our code. Extracted into
# separate folders, each becomes its own image layer, so a code change re-ships only the last one.
FROM --platform=$BUILDPLATFORM eclipse-temurin:21-jre AS extract
WORKDIR /x
COPY --from=build /src/application.jar .
RUN java -Djarmode=tools -jar application.jar extract --layers --destination extracted

# ---- 3. runtime: what actually runs ---------------------------------------------------
# The only per-platform stage: CI builds it for linux/amd64 (cloud nodes) and linux/arm64 (kind on
# an Apple Silicon Mac); the registry serves each node the variant for its CPU.
FROM eclipse-temurin:21-jre
WORKDIR /app

# Run as an ordinary user, not root: if the app is ever exploited, the attacker isn't root in the
# container. The app writes logs/kirana.log, so it must own /app.
RUN useradd --system --uid 10001 kirana && chown kirana /app
USER kirana

# Least-changing layer first, our own code last.
COPY --from=extract /x/extracted/dependencies/ ./
COPY --from=extract /x/extracted/spring-boot-loader/ ./
COPY --from=extract /x/extracted/snapshot-dependencies/ ./
COPY --from=extract /x/extracted/application/ ./

# The JVM sizes its heap from the container's memory limit, not the Mac's RAM.
# 75% for the heap leaves room for threads, metaspace and direct buffers. Kubernetes sets 55 (K1).
# JAVA_OPTS, not JAVA_TOOL_OPTIONS: the JVM announces JAVA_TOOL_OPTIONS on stderr at every start
# ("Picked up JAVA_TOOL_OPTIONS: ..."), the one log line that wasn't JSON (K5).
ENV JAVA_OPTS="-XX:MaxRAMPercentage=75"

# Documentation only: it doesn't open the port. `-p 8080:8080` (or a Kubernetes Service) does.
EXPOSE 8080

# A shell expands $JAVA_OPTS, then `exec` replaces itself with java: java stays PID 1 and gets
# SIGTERM directly (K3's clean shutdown depends on it).
ENTRYPOINT ["sh", "-c", "exec java $JAVA_OPTS -jar application.jar"]
