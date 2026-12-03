#!/usr/bin/env bash
# Construye y publica las 4 imágenes con tag = SHA corto del commit actual.
# Uso:  ./scripts-construir.sh <usuario-dockerhub>
# Antes: podman login docker.io   (el token se escribe en el prompt, nunca en Git)
set -euo pipefail
USUARIO="${1:?Uso: $0 <usuario-dockerhub>}"
TAG="$(git rev-parse --short HEAD)"
for s in frontend svc-productos svc-ordenes svc-vendedores; do
  IMG="docker.io/${USUARIO}/artesanias-${s}:${TAG}"
  echo ">>> ${IMG}"
  podman build -f "${s}/Containerfile" -t "${IMG}" .
  podman push "${IMG}"
done
echo
echo "Listo. Tag publicado: ${TAG}"
