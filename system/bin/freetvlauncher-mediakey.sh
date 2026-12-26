#!/usr/bin/env bash
# Envía una acción de reproducción (PlayPause / Next / Previous) a cualquier
# reproductor MPRIS activo (cualquiera) vía D-Bus. Así el mando
# puede controlar la reproducción de apps que no tienen interfaz pensada
# para D-pad, usando el mismo protocolo que ya exponen por defecto.
ACTION="${1:-PlayPause}"
# busctl viene con systemd: qdbus6 solo está en algunos escritorios KDE
for svc in $(busctl --user --acquired --no-legend list 2>/dev/null |
        awk '$1 ~ /^org\.mpris\.MediaPlayer2\./ { print $1 }'); do
    busctl --user call "$svc" /org/mpris/MediaPlayer2 org.mpris.MediaPlayer2.Player "$ACTION" >/dev/null 2>&1
done
exit 0
