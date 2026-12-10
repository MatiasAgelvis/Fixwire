# syntax=docker/dockerfile:1

# Build the shaded initiator jar. QuickFIX/J is pulled from Maven Central at
# build time; the runtime image only carries the jar.
FROM maven:3.9-eclipse-temurin-21 AS build

WORKDIR /app
COPY pom.xml ./
RUN mvn -q -B dependency:go-offline
COPY src ./src
RUN mvn -q -B package -DskipTests

FROM eclipse-temurin:21-jre

WORKDIR /app
COPY --from=build /app/target/interop-initiator.jar /app/initiator.jar

# QuickFIX/J writes its message store and session log here.
RUN mkdir -p /tmp/quickfixj/store /tmp/quickfixj/log

# The harness mounts the generated config at this path.
ENTRYPOINT ["java", "-jar", "/app/initiator.jar", "/app/initiator.cfg"]
