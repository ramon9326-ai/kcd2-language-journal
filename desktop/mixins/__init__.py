"""MainWindow mixins package."""
from __future__ import annotations

try:
    from mixins.audio_actions import AudioActionsMixin
    from mixins.choices_tab import ChoicesTabMixin
    from mixins.conversations_tab import ConversationsTabMixin
    from mixins.library_tab import LibraryTabMixin
    from mixins.search_and_feed import SearchAndFeedMixin
    from mixins.settings_and_steam import SettingsAndSteamMixin
    from mixins.ui_builders import UiBuildersMixin
    from mixins.vocab_tab import VocabTabMixin
except ImportError:
    from desktop.mixins.audio_actions import AudioActionsMixin
    from desktop.mixins.choices_tab import ChoicesTabMixin
    from desktop.mixins.conversations_tab import ConversationsTabMixin
    from desktop.mixins.library_tab import LibraryTabMixin
    from desktop.mixins.search_and_feed import SearchAndFeedMixin
    from desktop.mixins.settings_and_steam import SettingsAndSteamMixin
    from desktop.mixins.ui_builders import UiBuildersMixin
    from desktop.mixins.vocab_tab import VocabTabMixin

__all__ = [
    "AudioActionsMixin",
    "ChoicesTabMixin",
    "ConversationsTabMixin",
    "LibraryTabMixin",
    "SearchAndFeedMixin",
    "SettingsAndSteamMixin",
    "UiBuildersMixin",
    "VocabTabMixin",
]
