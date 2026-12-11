#!/usr/bin/env bash
# Envía una acción de reproducción (PlayPause / Next / Previous) a cualquier
# reproductor MPRIS activo (cualquiera) vía D-Bus. Así el mando
# puede controlar la reproducción de apps que no tienen interfaz pensada
# para D-pad, usando el mismo protocolo que ya exponen por defecto.
ACTION="${1:-PlayPause}"
for svc in $(qdbus6 2>/dev/null | grep '^org\.mpris\.MediaPlayer2\.'); do
    qdbus6 "$svc" /org/mpris/MediaPlayer2 "org.mpris.MediaPlayer2.Player.$ACTION" 2>/dev/null
done
exit 0
