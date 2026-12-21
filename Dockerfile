# Pythia EDC demo image. Two stages, both on the same pinned Alpine (musl, no glibc).
#
#   build:   JDK + git + Gradle build the two EDC connector JARs from a pinned
#            EDC Samples commit, then jlink cuts a Java runtime that holds only the
#            modules jdeps finds in those JARs.
#   runtime: that Java runtime, the Python standard library, the two JARs with the
#            config files the start scripts read, and our source. No JDK, no git, no
#            Gradle, no pip, no uv, no curl, no lsof.
#
# Why Alpine: python3 and the Java runtime come from one small musl base with few
# packages, where Debian slim needs about three times as many dpkg packages for the same.
#
# Bump the pins on purpose: base image digest, EDC_SAMPLES_COMMIT.
# 71a16a7 is the last EDC Samples commit that still has transfer/ (removed in e813912).

FROM alpine:3.24.4@sha256:f59abe656b692d901e184be3445e084786602108599d2a51d229c0f5a48c71bf AS build

RUN apk add --no-cache git openjdk17-jdk binutils

ARG EDC_SAMPLES_COMMIT=71a16a79ed3a60f3f4fd2c4cbed7d0386ef136cd
WORKDIR /build/edc-samples
RUN git init -q . \
 && git fetch -q --depth 1 https://github.com/eclipse-edc/Samples.git "$EDC_SAMPLES_COMMIT" \
 && git reset -q --hard FETCH_HEAD

RUN ./gradlew --no-daemon \
      :transfer:transfer-00-prerequisites:connector:build \
      :transfer:transfer-03-consumer-pull:provider-proxy-data-plane:build

ENV PROVIDER_JAR=transfer/transfer-03-consumer-pull/provider-proxy-data-plane/build/libs/connector.jar \
    CONSUMER_JAR=transfer/transfer-00-prerequisites/connector/build/libs/connector.jar

# The smallest Java runtime that runs both JARs: the modules jdeps finds, plus the ones
# the JVM loads by name at run time (TLS curves, unsafe access, JMX).
RUN mods="$(jdeps --multi-release 17 --ignore-missing-deps --print-module-deps "$PROVIDER_JAR" "$CONSUMER_JAR")" \
 && echo "jdeps modules: $mods" \
 && jlink --add-modules "$mods,jdk.crypto.ec,jdk.unsupported,java.management" \
      --strip-debug --no-header-files --no-man-pages --compress=2 --output /opt/jre

# Keep only what the start scripts read, in the same layout as the Samples checkout.
RUN mkdir -p /out/edc-samples/transfer/transfer-03-consumer-pull/resources/configuration \
             /out/edc-samples/transfer/transfer-00-prerequisites/resources/configuration \
 && for jar in "$PROVIDER_JAR" "$CONSUMER_JAR"; do \
      mkdir -p "/out/edc-samples/$(dirname "$jar")" && cp "$jar" "/out/edc-samples/$jar"; \
    done \
 && cp transfer/transfer-03-consumer-pull/resources/configuration/provider.properties \
       /out/edc-samples/transfer/transfer-03-consumer-pull/resources/configuration/ \
 && cp transfer/transfer-00-prerequisites/resources/configuration/consumer-configuration.properties \
       /out/edc-samples/transfer/transfer-00-prerequisites/resources/configuration/


FROM alpine:3.24.4@sha256:f59abe656b692d901e184be3445e084786602108599d2a51d229c0f5a48c71bf

RUN apk add --no-cache python3 \
 && adduser -D -u 10001 pythia

COPY --from=build /opt/jre /opt/jre
COPY --from=build /out/edc-samples /app/edc-samples
COPY src /app/src
COPY scripts /app/scripts

ENV JAVA_HOME=/opt/jre \
    PATH=/opt/jre/bin:$PATH \
    EDC_SAMPLES_DIR=/app/edc-samples \
    PYTHONPATH=/app/src \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app
USER pythia

# Default command (docker-compose overrides it per service).
CMD ["/bin/sh", "/app/scripts/start_provider.sh"]
