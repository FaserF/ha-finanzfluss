"""The Finanzfluss integration."""

from __future__ import annotations

import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import FinanzflussAPI
from .const import DOMAIN
from .coordinator import FinanzflussDataUpdateCoordinator

_LOGGER = logging.getLogger(__name__)
_MARKETPLACE_CHECKED_KEY = f"{DOMAIN}_marketplace_checked"

PLATFORMS: list[Platform] = [Platform.SENSOR]


async def async_ensure_marketplace_repo(
    hass: HomeAssistant, repo_full_name: str = "FaserF/ha-finance-hub"
) -> bool:
    """Register and auto-install the successor repo in HA Marketplace (triggers restart_required)."""
    for domain in ("marketplace", "hacs"):
        manager = hass.data.get(domain)
        if manager is None:
            continue
        target_repo = None
        repos = getattr(manager, "repositories", None)
        repo_iter = (
            list(repos.values())
            if isinstance(repos, dict)
            else list(getattr(repos, "list_all", []) or [])
        )
        for repo_obj in repo_iter:
            full_name = getattr(getattr(repo_obj, "data", None), "full_name", "") or ""
            if full_name.lower() == repo_full_name.lower():
                target_repo = repo_obj
                break
        if target_repo is None:
            register_fn = getattr(manager, "async_register_repository", None)
            if callable(register_fn):
                try:
                    await register_fn(repo_full_name, "integration")
                    repos = getattr(manager, "repositories", None)
                    repo_iter = (
                        list(repos.values())
                        if isinstance(repos, dict)
                        else list(getattr(repos, "list_all", []) or [])
                    )
                    for repo_obj in repo_iter:
                        full_name = (
                            getattr(getattr(repo_obj, "data", None), "full_name", "")
                            or ""
                        )
                        if full_name.lower() == repo_full_name.lower():
                            target_repo = repo_obj
                            break
                except Exception as err:  # noqa: BLE001
                    _LOGGER.debug(
                        "Could not register %s in %s: %s", repo_full_name, domain, err
                    )
        if target_repo is not None:
            if not getattr(getattr(target_repo, "data", None), "installed", False):
                install_fn = getattr(target_repo, "async_install", None)
                if callable(install_fn):
                    try:
                        await install_fn()
                    except Exception as err:  # noqa: BLE001
                        _LOGGER.debug(
                            "Could not auto-install %s: %s", repo_full_name, err
                        )
            return True
    return False


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Finanzfluss from a config entry."""
    _LOGGER.error(
        "CRITICAL: Integration '%s' is DEPRECATED and no longer maintained. "
        "Please migrate to https://github.com/FaserF/ha-finance-hub and remove this integration.",
        DOMAIN,
    )
    ir.async_create_issue(
        hass,
        DOMAIN,
        f"deprecated_integration_{entry.entry_id}",
        is_fixable=False,
        is_persistent=True,
        severity=ir.IssueSeverity.ERROR,
        translation_key="deprecated_integration",
        learn_more_url="https://github.com/FaserF/ha-finance-hub",
    )
    if not hass.data.get(_MARKETPLACE_CHECKED_KEY):
        hass.data[_MARKETPLACE_CHECKED_KEY] = True
        hass.async_create_task(async_ensure_marketplace_repo(hass))
    session = async_get_clientsession(hass)
    api = FinanzflussAPI(session)

    coordinator = FinanzflussDataUpdateCoordinator(hass, api, entry)

    # Load cache (anti-ban restart resistance)
    await coordinator.async_load_cache()

    hass.data.setdefault(DOMAIN, {})[entry.entry_id] = coordinator

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    entry.async_create_background_task(
        hass,
        coordinator.async_refresh(),
        f"{DOMAIN}_first_refresh_{entry.entry_id}",
    )

    return True


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload the entry when options are updated."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    if unload_ok := await hass.config_entries.async_unload_platforms(entry, PLATFORMS):
        hass.data[DOMAIN].pop(entry.entry_id)

    return unload_ok
