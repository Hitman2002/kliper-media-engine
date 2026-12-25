#!/bin/bash
# usage: matrix.sh SENDERVER RECVVER MODE [PACKETS]
S=$1; R=$2; MODE=$3; P=${4:-3000}
N=kliper-sec12-net
docker network inspect $N >/dev/null 2>&1 || docker network create --internal $N >/dev/null
docker rm -f sec12-rx >/dev/null 2>&1
docker run -d --name sec12-rx ${RETRY:+-e TAIL_RETRY_MS=$RETRY} -e TAIL_LAT=${LAT:-120} --network $N kliper-sec12-tail:$R recv 9000 >/dev/null
sleep 1
docker run --rm -e TAIL_GAP_MS=${GAP:-0} -e TAIL_LAT=${LAT:-120} --network $N kliper-sec12-tail:$S send $(docker inspect -f "{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}" sec12-rx) 9000 $P $MODE 2>&1 | sed 's/^/  tx: /' | grep -E "close|connect|send" 
sleep 4
docker logs sec12-rx 2>&1 | grep -E "receiver:|retry" | sed 's/^/  rx: /'
docker rm -f sec12-rx >/dev/null 2>&1
