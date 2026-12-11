"""Interface sounds: assets/sounds/<name>.wav played through the pygame mixer."""
from pathlib import Path

SOUNDS_DIR = Path(__file__).resolve().parent.parent / 'assets' / 'sounds'
NAMES = ('navigate', 'select', 'back')


class Sounds:
    def __init__(self, enabled=False):
        self.enabled = enabled
        self._clips = None      # loaded on first use: no audio device while muted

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
        if self._clips is None:
            self._clips = self._load()
        clip = self._clips.get(name)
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
