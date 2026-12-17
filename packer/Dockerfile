FROM debian:trixie

ENV IN_DOCKER=true

RUN apt-get update && apt-get install -y curl ca-certificates lsb-release
COPY debian_13_appinstall.sh /tmp/debian_13_appinstall.sh
RUN bash /tmp/debian_13_appinstall.sh
RUN rm -f /tmp/debian_13_appinstall.sh
