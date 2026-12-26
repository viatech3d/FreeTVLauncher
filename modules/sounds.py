"""Interface sounds: assets/sounds/<name>.wav played through the pygame mixer."""
import time
from pathlib import Path

SOUNDS_DIR = Path(__file__).resolve().parent.parent / 'assets' / 'sounds'
NAMES = ('navigate', 'select', 'back')
RETRY_S = 10


class Sounds:
    def __init__(self, enabled=False):
        self.enabled = enabled
        self._clips = None      # loaded on first use: no audio device while muted
        self._retry_at = 0.0

    def _load(self):
        clips = {}
        try:
            import pygame
            pygame.mixer.init()
            for name in NAMES:
                clips[name] = pygame.mixer.Sound(str(SOUNDS_DIR / f'{name}.wav'))
        except Exception as e:
            print(f"[sounds] unavailable: {e}")
        return clips

    def _play(self, name):
        if not self.enabled:
            return
        if self._clips is None and time.monotonic() >= self._retry_at:
            # the sound server may start after the launcher
            self._clips = self._load() or None
            self._retry_at = time.monotonic() + RETRY_S
        clip = (self._clips or {}).get(name)
        if clip:
            clip.play()

    def navigate(self):
        self._play('navigate')

    def select(self):
        self._play('select')

    def back(self):
        self._play('back')

    def cleanup(self):
        if self._clips:
            import pygame
            pygame.mixer.quit()
        self._clips = None
