from __future__ import annotations

from dataclasses import dataclass

from app.application.profile import DashboardLayout


@dataclass(frozen=True, slots=True)
class NavigationItem:
    href: str
    label: str
    module: str | None = None

    @property
    def key(self) -> str:
        return self.href


@dataclass(frozen=True, slots=True)
class HomeCard:
    key: str
    label: str


NAVIGATION = {
    item.key: item
    for item in (
        NavigationItem("/", "Home"),
        NavigationItem("/daily", "Daily"),
        NavigationItem("/priorities", "Priorities"),
        NavigationItem("/weekly-review", "Weekly Review"),
        NavigationItem("/goals", "Timeline & Wishlist"),
        NavigationItem("/personal", "Personal"),
        NavigationItem("/diary", "Diary"),
        NavigationItem("/clubs", "SHPE Calendar"),
        NavigationItem("/applications", "Applications", "career"),
        NavigationItem("/shpe", "SHPE", "shpe"),
        NavigationItem("/news", "News", "news"),
        NavigationItem("/system", "System"),
        NavigationItem("/profile", "Profile"),
        NavigationItem("/budget", "Budget"),
        NavigationItem("/calendar", "Calendar"),
    )
}
HOME_CARDS = {
    card.key: card
    for card in (
        HomeCard("today", "Today"),
        HomeCard("today-priorities", "Today's Top 3"),
        HomeCard("todos", "My to-dos"),
        HomeCard("habits", "Today’s habits"),
        HomeCard("attention", "Needs attention"),
        HomeCard("starred-email", "Starred Gmail"),
        HomeCard("portfolio", "Portfolio"),
        HomeCard("weather", "Weather"),
    )
}

def _current_order(saved: tuple[str, ...], default: tuple[str, ...]) -> tuple[str, ...]:
    known = set(default)
    return tuple(dict.fromkeys(key for key in (*saved, *default) if key in known))


def _visible_navigation(
    enabled_modules: frozenset[str], shpe_calendar_enabled: bool
) -> dict[str, NavigationItem]:
    return {
        item.key: item
        for item in NAVIGATION.values()
        if (item.module is None or item.module in enabled_modules)
        and (item.href != "/clubs" or shpe_calendar_enabled)
    }


def navigation_items(
    saved_order: tuple[str, ...], enabled_modules: frozenset[str], shpe_calendar_enabled: bool
) -> tuple[NavigationItem, ...]:
    visible = _visible_navigation(enabled_modules, shpe_calendar_enabled)
    return tuple(visible[key] for key in _current_order(saved_order, tuple(NAVIGATION)) if key in visible)


def home_card_order(saved_order: tuple[str, ...]) -> tuple[str, ...]:
    return _current_order(saved_order, tuple(HOME_CARDS))


def reorder_dashboard(
    saved: DashboardLayout,
    nav_order: tuple[str, ...],
    home_order: tuple[str, ...],
    enabled_modules: frozenset[str],
    shpe_calendar_enabled: bool,
) -> DashboardLayout:
    visible = _visible_navigation(enabled_modules, shpe_calendar_enabled)
    if (
        len(nav_order) != len(visible)
        or set(nav_order) != visible.keys()
        or len(home_order) != len(HOME_CARDS)
        or set(home_order) != HOME_CARDS.keys()
    ):
        raise ValueError("Include each available item once. Reload Customize and try again.")

    submitted = iter(nav_order)
    full_order = _current_order(saved.nav_order, tuple(NAVIGATION))
    # Leave a disabled tab in its saved slot so it returns there if enabled again.
    return DashboardLayout(
        tuple(next(submitted) if key in visible else key for key in full_order), home_order
    )
