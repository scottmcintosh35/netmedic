FROM python:3.13-alpine AS build
WORKDIR /src
COPY . .
RUN sh build.sh

FROM python:3.13-alpine
LABEL org.opencontainers.image.source="https://github.com/scottmcintosh35/netmedic" \
      org.opencontainers.image.description="Linux network troubleshooting toolkit with a browser interface" \
      org.opencontainers.image.licenses="MIT"
# nft and iptables let `netmedic firewall` read the host's rules; ip provides --netns.
RUN apk add --no-cache openssh-client openssh-keygen nftables iptables iproute2-minimal
# Only for encrypted backups and the stored logins of the Live Terminal. Everything else is the Python standard library.
RUN pip install --no-cache-dir --only-binary :all: --root-user-action ignore "cryptography>=46"
# Optional shell companion runs as a separate container, never in the web process.
RUN apk add --no-cache bash bind-tools iputils && for n in $(seq 22001 22016); do addgroup -g "$n" "term$n" && adduser -D -H -u "$n" -G "term$n" -s /bin/bash "term$n" || exit 1; done
COPY shell-companion.py /usr/local/lib/netmedic-shell.py
COPY --from=build /src/dist/netmedic /usr/local/bin/netmedic
COPY LICENSE /usr/share/licenses/netmedic/LICENSE
COPY netmedic/webui/xterm-license.txt /usr/share/licenses/netmedic/xterm-license.txt
ENV NETMEDIC_DATA=/data XDG_STATE_HOME=/data NETMEDIC_BIND=0.0.0.0 NETMEDIC_PORT=8787 PYTHONUNBUFFERED=1 LANG=C.UTF-8
VOLUME /data
EXPOSE 8787
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s CMD ["python3", "-c", "import os,ssl,urllib.request as u; c=ssl._create_unverified_context(); b=os.environ['NETMEDIC_BIND']; h='127.0.0.1' if b=='0.0.0.0' else '[::1]' if b=='::' else b; u.urlopen('http%s://%s:%s/healthz' % ('s' if os.environ.get('NETMEDIC_CERT') else '', h, os.environ['NETMEDIC_PORT']), timeout=4, **({'context': c} if os.environ.get('NETMEDIC_CERT') else {}))"]
ENTRYPOINT ["netmedic"]
CMD ["web"]
