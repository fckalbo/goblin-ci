#!/usr/bin/env bash
# Issue Goblin farm CA + leaf. Never Amastan cert-rotator. Never .78 / .79 / 0.0.0.0.
# Usage: HOST=192.168.122.80 CERTS_DIR=/home/goblin/goblin/certs ./scripts/issue-goblin-ca.sh
set -euo pipefail

HOST="${HOST:?HOST is required}"
CERTS="${CERTS_DIR:-./certs}"

if [[ "$HOST" == "192.168.122.78" || "$HOST" == "192.168.122.79" || "$HOST" == "0.0.0.0" ]]; then
  echo "refusing CA/leaf bind IP $HOST" >&2
  exit 1
fi

mkdir -p "$CERTS"
chmod 700 "$CERTS" 2>/dev/null || true

need_ca=0
need_leaf=0
[[ -f "$CERTS/ca.crt" && -f "$CERTS/ca.key" ]] || need_ca=1
[[ -f "$CERTS/tls.crt" && -f "$CERTS/tls.key" ]] || need_leaf=1

if [[ -f "$CERTS/tls.crt" ]]; then
  subj="$(openssl x509 -in "$CERTS/tls.crt" -noout -subject)"
  iss="$(openssl x509 -in "$CERTS/tls.crt" -noout -issuer)"
  if [[ "$subj" == "$iss" ]]; then
    echo "replacing self-signed leaf (Safari cannot treat a leaf as a CA)"
    need_leaf=1
  fi
  if [[ -f "$CERTS/ca.crt" ]] && ! openssl verify -CAfile "$CERTS/ca.crt" "$CERTS/tls.crt" >/dev/null 2>&1; then
    need_leaf=1
  fi
fi

if [[ "$need_ca" -eq 1 ]]; then
  openssl req -x509 -newkey rsa:2048 -nodes -days 825 \
    -keyout "$CERTS/ca.key" -out "$CERTS/ca.crt" \
    -subj "/CN=Goblin Farm CA" \
    -addext "basicConstraints=critical,CA:TRUE" \
    -addext "keyUsage=critical,keyCertSign,cRLSign"
  chmod 600 "$CERTS/ca.key"
  chmod 644 "$CERTS/ca.crt"
  need_leaf=1
fi

if [[ "$need_leaf" -eq 1 ]]; then
  ext="$CERTS/leaf.ext"
  cat >"$ext" <<EOF
subjectAltName=IP:${HOST},DNS:goblin-01
basicConstraints=CA:FALSE
keyUsage=digitalSignature,keyEncipherment
extendedKeyUsage=serverAuth
EOF
  openssl req -newkey rsa:2048 -nodes \
    -keyout "$CERTS/tls.key" -out "$CERTS/tls.csr" \
    -subj "/CN=goblin-01"
  openssl x509 -req -in "$CERTS/tls.csr" \
    -CA "$CERTS/ca.crt" -CAkey "$CERTS/ca.key" -CAcreateserial \
    -out "$CERTS/tls.crt" -days 825 -extfile "$ext"
  rm -f "$CERTS/tls.csr" "$ext"
  chmod 600 "$CERTS/tls.key"
  chmod 644 "$CERTS/tls.crt"
fi

chmod 644 "$CERTS/ca.crt" "$CERTS/tls.crt"
openssl verify -CAfile "$CERTS/ca.crt" "$CERTS/tls.crt"
echo "Goblin CA $CERTS/ca.crt  leaf SAN IP:$HOST  (not Amastan cert-rotator)"
