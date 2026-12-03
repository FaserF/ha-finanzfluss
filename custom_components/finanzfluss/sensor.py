"""Sensor platform for Finanzfluss integration."""

from __future__ import annotations

from typing import Any, cast

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import CONF_FALLBACK_CALCULATION, DOMAIN
from .coordinator import FinanzflussDataUpdateCoordinator


async def async_setup_entry(
    hass: HomeAssistant,
    config_entry: ConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up Finanzfluss sensor entities based on a config entry."""
    coordinator: FinanzflussDataUpdateCoordinator = hass.data[DOMAIN][
        config_entry.entry_id
    ]

    entities: list[SensorEntity] = [
        FinanzflussNetWorthSensor(coordinator),
        FinanzflussMonthlyIncomeSensor(coordinator),
        FinanzflussMonthlyExpensesSensor(coordinator),
        FinanzflussMonthlyBalanceSensor(coordinator),
        FinanzflussMonthlySavingsRateSensor(coordinator),
        FinanzflussTransactionCountSensor(coordinator),
        FinanzflussLastTransactionSensor(coordinator),
        FinanzflussInflationSensor(coordinator),
        FinanzflussBudgetTotalSensor(coordinator),
        FinanzflussBudgetSpentSensor(coordinator),
        FinanzflussBudgetRemainingTotalSensor(coordinator),
        FinanzflussSubscriptionSensor(coordinator),
    ]

    async_add_entities(entities)

    added_dynamic: set[str] = set()

    @callback
    def _async_add_dynamic_entities() -> None:
        if not coordinator.data:
            return
        dyn: list[SensorEntity] = []

        for account in coordinator.data.get("accounts", []):
            key = f"acct_{account['id']}"
            if key not in added_dynamic:
                added_dynamic.add(key)
                dyn.append(FinanzflussAccountSensor(coordinator, account["id"]))

        for bucket in (coordinator.data.get("budgets") or {}).get("buckets", []):
            key = f"bucket_{bucket['id']}"
            if key not in added_dynamic:
                added_dynamic.add(key)
                dyn.append(FinanzflussBudgetBucketSensor(coordinator, bucket["id"]))
                dyn.append(
                    FinanzflussBudgetBucketRemainingSensor(coordinator, bucket["id"])
                )

        sub = coordinator.data.get("subscription") or {}
        has_plus = (
            sub.get("tier") == "plus"
            or sub.get("isActive") is True
            or bool((coordinator.data.get("investments") or {}).get("positions"))
            or bool((coordinator.data.get("investments") or {}).get("breakdown"))
        )
        if has_plus:
            if "inv_total" not in added_dynamic:
                added_dynamic.add("inv_total")
                dyn.append(FinanzflussInvestmentTotalSensor(coordinator))
            investments = (coordinator.data.get("investments") or {}).get(
                "breakdown"
            ) or (coordinator.data.get("investments") or {}).get("positions", [])
            for position in investments:
                key = f"inv_{position['id']}"
                if key not in added_dynamic:
                    added_dynamic.add(key)
                    dyn.append(
                        FinanzflussInvestmentPositionSensor(coordinator, position["id"])
                    )

        for order in coordinator.data.get("exemption_orders", []):
            order_id = (
                order.get("id")
                or (
                    order.get("account", {}).get("id")
                    if isinstance(order.get("account"), dict)
                    else None
                )
                or order.get("bank")
            )
            if order_id is not None and f"ex_{order_id}" not in added_dynamic:
                added_dynamic.add(f"ex_{order_id}")
                dyn.append(FinanzflussExemptionOrderSensor(coordinator, order_id))

        if dyn:
            async_add_entities(dyn)

    config_entry.async_on_unload(
        coordinator.async_add_listener(_async_add_dynamic_entities)
    )
    _async_add_dynamic_entities()


class FinanzflussBaseEntity(
    CoordinatorEntity[FinanzflussDataUpdateCoordinator], SensorEntity
):
    """Base class for all Finanzfluss entities sharing device registration."""

    _attr_has_entity_name = True

    def __init__(
        self, coordinator: FinanzflussDataUpdateCoordinator, entry_id: str | None = None
    ) -> None:
        """Initialize the base entity."""
        super().__init__(coordinator)
        if entry_id is None:
            entry_id = (
                coordinator.config_entry.entry_id if coordinator.config_entry else ""
            )
        self._entry_id = entry_id
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry_id)},
            name="Finanzfluss Copilot",
            manufacturer="Finflow GmbH",
            model="Finanzfluss Copilot Dashboard",
            configuration_url="https://www.finanzfluss.de/user",
        )


class FinanzflussAccountSensor(FinanzflussBaseEntity):
    """Representation of a Finanzfluss Account Sensor."""

    def __init__(
        self, coordinator: FinanzflussDataUpdateCoordinator, account_id: int
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self._account_id = account_id
        self._attr_unique_id = f"finanzfluss_account_{self._entry_id}_{account_id}"
        self._attr_device_class = SensorDeviceClass.MONETARY
        self._attr_state_class = SensorStateClass.TOTAL

    @property
    def _account(self) -> dict[str, Any] | None:
        for account in self.coordinator.data.get("accounts", []):
            if account["id"] == self._account_id:
                return cast(dict[str, Any], account)
        return None

    @property
    def name(self) -> str | None:
        """Return the name of the sensor."""
        account = self._account
        if account:
            return f"Account {account.get('name', '')}"
        return f"Account {self._account_id}"

    def _get_tr_live_portfolio(self) -> tuple[float | None, dict[str, Any]]:
        """Query ha-traderepublic sensor state in Home Assistant if available."""
        hass = getattr(self.coordinator, "hass", None)
        if not hass or not getattr(hass, "states", None):
            return None, {}
        for eid in (
            "sensor.trade_republic_portfolio_portfolio_value",
            "sensor.traderepublic_portfolio_value",
        ):
            st = hass.states.get(eid)
            raw_state = getattr(st, "state", None) if st else None
            if isinstance(raw_state, str) and raw_state not in (
                "unavailable",
                "unknown",
                "",
            ):
                try:
                    val = float(raw_state)
                    if val > 0:
                        return val, dict(getattr(st, "attributes", None) or {})
                except (ValueError, TypeError):
                    pass
        return None, {}

    @property
    def native_value(self) -> float | None:
        """Return the state of the sensor."""
        account = self._account
        if not account:
            return None
        val = account.get("balance")
        if (val is None or val == 0) and account.get("type") == "01_depot":
            val = (
                account.get("marketValue")
                or account.get("portfolioValue")
                or account.get("totalValue")
                or account.get("currentValue")
                or account.get("value")
                or 0.0
            )
            acc_name = str(account.get("name") or account.get("bankName") or "").lower()
            if (not val or val == 0.0) and "trade republic" in acc_name:
                tr_val, _ = self._get_tr_live_portfolio()
                if tr_val is not None:
                    val = tr_val
                else:
                    fallback_enabled = (
                        self.coordinator.config_entry.options.get(
                            CONF_FALLBACK_CALCULATION, True
                        )
                        if self.coordinator.config_entry
                        else True
                    )
                    if fallback_enabled:
                        est = self.coordinator.data.get(
                            "estimated_investment_total", 0.0
                        )
                        if est and est > 0:
                            val = float(est)
        return cast(float | None, val)

    @property
    def native_unit_of_measurement(self) -> str | None:
        """Return the unit of measurement."""
        account = self._account
        return account.get("currency", "EUR") if account else "EUR"

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return the state attributes."""
        account = self._account
        if not account:
            return None
        attrs: dict[str, Any] = {
            "id": account.get("id"),
            "type": account.get("type"),
            "bank_name": account.get("bankName"),
            "iban": account.get("iban"),
            "is_hidden": account.get("isHidden"),
            "last_sync": account.get("lastSync"),
            "bank_connection_type": account.get("bankConnectionType"),
        }
        # Aggregate holdings details inside the depot account entity to avoid entity spam
        if account.get("type") == "01_depot":
            investments = self.coordinator.data.get("investments") or {}
            positions = investments.get("breakdown") or investments.get("positions", [])
            depot_positions = []
            total_gain = 0.0
            total_purchase = 0.0
            for p in positions:
                # Map investments referencing this depot account ID
                # (some API endpoints link via accountId)
                if p.get("accountId") == self._account_id or str(
                    p.get("accountId")
                ) == str(self._account_id):
                    depot_positions.append(
                        {
                            "name": p.get("name"),
                            "isin": p.get("isin"),
                            "quantity": p.get("quantity"),
                            "market_value": p.get("marketValue", p.get("amount")),
                            "purchase_value": p.get("purchaseValue"),
                            "gain": p.get("gain"),
                            "gain_percent": p.get("gainPercent"),
                        }
                    )
                    total_gain += p.get("gain", 0) or 0
                    total_purchase += p.get("purchaseValue", 0) or 0

            if depot_positions:
                attrs["positions"] = depot_positions
                attrs["total_gain"] = total_gain
                attrs["total_purchase_value"] = total_purchase
                if total_purchase > 0:
                    attrs["total_gain_percent"] = round(
                        (total_gain / total_purchase) * 100, 2
                    )
        return attrs


class FinanzflussNetWorthSensor(FinanzflussBaseEntity):
    """Representation of a Finanzfluss Net Worth (Gesamtvermögen) Sensor."""

    def __init__(self, coordinator: FinanzflussDataUpdateCoordinator) -> None:
        """Initialize the sensor."""
        entry_id = coordinator.config_entry.entry_id if coordinator.config_entry else ""
        super().__init__(coordinator, entry_id)
        self._attr_unique_id = f"finanzfluss_net_worth_{entry_id}"
        self._attr_translation_key = "net_worth"
        self._attr_device_class = SensorDeviceClass.MONETARY
        self._attr_state_class = SensorStateClass.TOTAL
        self._attr_native_unit_of_measurement = "EUR"

    def _get_tr_live_portfolio_value(self) -> float | None:
        """Return live portfolio value from ha-traderepublic if available and numeric."""
        hass = getattr(self.coordinator, "hass", None)
        if not hass or not getattr(hass, "states", None):
            return None
        for eid in (
            "sensor.trade_republic_portfolio_portfolio_value",
            "sensor.traderepublic_portfolio_value",
        ):
            st = hass.states.get(eid)
            raw_state = getattr(st, "state", None) if st else None
            if isinstance(raw_state, str) and raw_state not in (
                "unavailable",
                "unknown",
                "",
            ):
                try:
                    val = float(raw_state)
                    if val > 0:
                        return val
                except (ValueError, TypeError):
                    pass
        return None

    @property
    def native_value(self) -> float | None:
        """Calculate total net worth: accounts balance + investments totalValue (if not already included in accounts)."""
        accounts = self.coordinator.data.get("accounts", [])

        total_accounts = 0.0

        for account in accounts:
            if account.get("isHidden"):
                continue
            acc_type = account.get("type")
            balance = account.get("balance") or 0.0

            if acc_type == "01_depot" and balance == 0:
                balance = (
                    account.get("marketValue")
                    or account.get("portfolioValue")
                    or account.get("totalValue")
                    or account.get("currentValue")
                    or account.get("value")
                    or 0.0
                )
            total_accounts += balance

        investments_total = 0.0
        investments_data = self.coordinator.data.get("investments")
        if investments_data and isinstance(investments_data, dict):
            positions = investments_data.get("breakdown") or investments_data.get(
                "positions", []
            )
            investments_total = (
                investments_data.get("totalMarketValue")
                or investments_data.get("totalValue")
                or sum(p.get("amount", p.get("marketValue", 0)) for p in positions)
            )

        # Check for active Plus subscription
        sub = self.coordinator.data.get("subscription") or {}
        has_plus = (
            sub.get("tier") == "plus"
            or sub.get("isActive") is True
            or (investments_data is not None and bool(investments_total))
        )

        if has_plus:
            # Native behavior: Add native investments totalValue if provided
            return float(total_accounts + investments_total)

        fallback_enabled = (
            self.coordinator.config_entry.options.get(CONF_FALLBACK_CALCULATION, True)
            if self.coordinator.config_entry
            else True
        )
        if not fallback_enabled:
            return float(total_accounts)

        # Prefer live Trade Republic portfolio value if ha-traderepublic is active
        tr_live = self._get_tr_live_portfolio_value()
        if tr_live is not None:
            return float(total_accounts + tr_live)

        # Fallback behavior (No Plus subscription): Add estimated investment transactions sum
        tx_est = self.coordinator.data.get("estimated_investment_total", 0.0)
        return float(total_accounts + tx_est)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return rich breakdown and analytics attributes."""
        accounts = self.coordinator.data.get("accounts", [])
        investments_data = self.coordinator.data.get("investments")
        transactions_data = self.coordinator.data.get("transactions") or {}

        cash_total = sum(
            a.get("balance", 0) or 0
            for a in accounts
            if not a.get("isHidden") and a.get("type") != "01_depot"
        )

        fallback_enabled = (
            self.coordinator.config_entry.options.get(CONF_FALLBACK_CALCULATION, True)
            if self.coordinator.config_entry
            else True
        )

        inv_total = 0.0
        if investments_data and isinstance(investments_data, dict):
            positions = investments_data.get("breakdown") or investments_data.get(
                "positions", []
            )
            inv_total = (
                investments_data.get("totalMarketValue")
                or investments_data.get("totalValue")
                or sum(p.get("amount", p.get("marketValue", 0)) for p in positions)
            )
        if inv_total == 0 and fallback_enabled:
            tr_live = self._get_tr_live_portfolio_value()
            inv_total = (
                tr_live
                if tr_live is not None
                else self.coordinator.data.get("estimated_investment_total", 0.0)
            )

        # Analyze transactions for dividends, interest, and gains
        dividends_total = 0.0
        interest_total = 0.0
        realized_gains = 0.0

        tx_list = (
            transactions_data.get("transactions", [])
            if isinstance(transactions_data, dict)
            else []
        )
        for tx in tx_list:
            purpose = str(tx.get("purpose", "")).lower()
            name = str(tx.get("name", "")).lower()
            amt = tx.get("amount", 0) or 0

            if amt > 0:
                if any(
                    k in purpose or k in name
                    for k in ("dividende", "ausschüttung", "coupon")
                ):
                    dividends_total += amt
                elif any(
                    k in purpose or k in name
                    for k in ("zins", "zinsen", "zinsgutschrift")
                ):
                    interest_total += amt
                elif any(
                    k in purpose or k in name for k in ("gewinn", "ertrag", "verkauf")
                ):
                    realized_gains += amt

        sub = self.coordinator.data.get("subscription") or {}

        attrs: dict[str, Any] = {
            "cash_total": round(cash_total, 2),
            "investments_total": round(inv_total, 2),
            "allocation": {
                "cash": round(cash_total, 2),
                "investments": round(inv_total, 2),
            },
            "dividends_total": round(dividends_total, 2),
            "interest_total": round(interest_total, 2),
            "realized_gains_total": round(realized_gains, 2),
            "total_income_gains": round(
                dividends_total + interest_total + realized_gains, 2
            ),
            "subscription_tier": sub.get("tier")
            if "tier" in sub
            else ("plus" if sub.get("hasPlusRole") else "free"),
            "account_count": len(accounts),
            "accounts": [
                {
                    "id": a.get("id"),
                    "name": a.get("name"),
                    "type": a.get("type"),
                    "balance": a.get("balance"),
                    "currency": a.get("currency"),
                }
                for a in accounts
            ],
        }
        if not investments_data:
            attrs["investments_note"] = "No investment data available"
        return attrs


class FinanzflussInflationSensor(FinanzflussBaseEntity):
    """Representation of a Finanzfluss Inflation Rate Sensor."""

    # Unimportant entity -> disabled by default
    _attr_entity_registry_enabled_default = False

    def __init__(self, coordinator: FinanzflussDataUpdateCoordinator) -> None:
        """Initialize the sensor."""
        entry_id = coordinator.config_entry.entry_id if coordinator.config_entry else ""
        super().__init__(coordinator, entry_id)
        self._attr_unique_id = f"finanzfluss_inflation_{entry_id}"
        self._attr_translation_key = "inflation_rate"
        self._attr_state_class = SensorStateClass.MEASUREMENT
        self._attr_native_unit_of_measurement = "%"

    @property
    def native_value(self) -> float | None:
        """Return the state of the sensor."""
        default_val = None
        rows = self.coordinator.data.get("inflation", [])
        if rows:
            return cast(float | None, rows[-1].get("inflationRate"))
        return default_val

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return the state attributes."""
        rows = self.coordinator.data.get("inflation", [])
        if rows:
            last = rows[-1]
            return {
                "date": last.get("date"),
                "consumer_price_index": last.get("consumerPriceIndex"),
                "history": rows,
            }
        return None


class FinanzflussBudgetTotalSensor(FinanzflussBaseEntity):
    """Representation of a Finanzfluss Budget Total Limit Sensor."""

    # Unimportant entity -> disabled by default
    _attr_entity_registry_enabled_default = False

    def __init__(self, coordinator: FinanzflussDataUpdateCoordinator) -> None:
        """Initialize the sensor."""
        entry_id = coordinator.config_entry.entry_id if coordinator.config_entry else ""
        super().__init__(coordinator, entry_id)
        self._attr_unique_id = f"finanzfluss_budget_total_{entry_id}"
        self._attr_translation_key = "budget_total"
        self._attr_device_class = SensorDeviceClass.MONETARY
        self._attr_native_unit_of_measurement = "EUR"

    @property
    def native_value(self) -> float | None:
        """Return the state of the sensor."""
        budgets = self.coordinator.data.get("budgets", {})
        if budgets:
            return cast(float | None, budgets.get("totals", {}).get("amount"))
        return None


class FinanzflussBudgetSpentSensor(FinanzflussBaseEntity):
    """Representation of a Finanzfluss Budget Total Spent Sensor."""

    # Unimportant entity -> disabled by default
    _attr_entity_registry_enabled_default = False

    def __init__(self, coordinator: FinanzflussDataUpdateCoordinator) -> None:
        """Initialize the sensor."""
        entry_id = coordinator.config_entry.entry_id if coordinator.config_entry else ""
        super().__init__(coordinator, entry_id)
        self._attr_unique_id = f"finanzfluss_budget_spent_{entry_id}"
        self._attr_translation_key = "budget_spent"
        self._attr_device_class = SensorDeviceClass.MONETARY
        self._attr_state_class = SensorStateClass.TOTAL
        self._attr_native_unit_of_measurement = "EUR"

    @property
    def native_value(self) -> float | None:
        """Return the state of the sensor."""
        budgets = self.coordinator.data.get("budgets", {})
        if budgets:
            return cast(float | None, budgets.get("totals", {}).get("spent"))
        return None


class FinanzflussBudgetRemainingTotalSensor(FinanzflussBaseEntity):
    """Representation of a Finanzfluss Budget Remaining Sensor."""

    def __init__(self, coordinator: FinanzflussDataUpdateCoordinator) -> None:
        """Initialize the sensor."""
        entry_id = coordinator.config_entry.entry_id if coordinator.config_entry else ""
        super().__init__(coordinator, entry_id)
        self._attr_unique_id = f"finanzfluss_budget_remaining_{entry_id}"
        self._attr_translation_key = "budget_remaining"
        self._attr_device_class = SensorDeviceClass.MONETARY
        self._attr_state_class = SensorStateClass.TOTAL
        self._attr_native_unit_of_measurement = "EUR"

    @property
    def native_value(self) -> float | None:
        """Return the state of the sensor."""
        budgets = self.coordinator.data.get("budgets", {})
        if budgets:
            totals = budgets.get("totals", {})
            amount = totals.get("amount") or 0
            spent = totals.get("spent") or 0
            return float(amount - spent)
        return None


class FinanzflussBudgetBucketSensor(FinanzflussBaseEntity):
    """Representation of a Finanzfluss Budget Bucket Sensor."""

    def __init__(
        self, coordinator: FinanzflussDataUpdateCoordinator, bucket_id: int
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self._bucket_id = bucket_id
        self._attr_unique_id = (
            f"finanzfluss_budget_bucket_{self._entry_id}_{bucket_id}"
        )
        self._attr_device_class = SensorDeviceClass.MONETARY
        self._attr_state_class = SensorStateClass.TOTAL
        self._attr_native_unit_of_measurement = "EUR"

    @property
    def _bucket(self) -> dict[str, Any] | None:
        buckets = self.coordinator.data.get("budgets", {}).get("buckets", [])
        for bucket in buckets:
            if bucket["id"] == self._bucket_id:
                return cast(dict[str, Any], bucket)
        return None

    @property
    def name(self) -> str | None:
        """Return the name of the sensor."""
        bucket = self._bucket
        if bucket:
            return f"Budget {bucket.get('title', '')}"
        return f"Budget {self._bucket_id}"

    @property
    def native_value(self) -> float | None:
        """Return the state of the sensor."""
        bucket = self._bucket
        return cast(float | None, bucket.get("spent")) if bucket else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return the state attributes."""
        bucket = self._bucket
        if not bucket:
            return None
        return {
            "id": bucket.get("id"),
            "limit": bucket.get("amount"),
            "category_slug": bucket.get("categorySlug"),
            "color": bucket.get("color"),
        }


class FinanzflussBudgetBucketRemainingSensor(FinanzflussBaseEntity):
    """Representation of a Finanzfluss Budget Bucket Remaining Sensor."""

    # Secondary budget entity -> disabled by default
    _attr_entity_registry_enabled_default = False

    def __init__(
        self, coordinator: FinanzflussDataUpdateCoordinator, bucket_id: int
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self._bucket_id = bucket_id
        self._attr_unique_id = (
            f"finanzfluss_budget_bucket_remaining_{self._entry_id}_{bucket_id}"
        )
        self._attr_device_class = SensorDeviceClass.MONETARY
        self._attr_state_class = SensorStateClass.TOTAL
        self._attr_native_unit_of_measurement = "EUR"

    @property
    def _bucket(self) -> dict[str, Any] | None:
        buckets = self.coordinator.data.get("budgets", {}).get("buckets", [])
        for bucket in buckets:
            if bucket["id"] == self._bucket_id:
                return cast(dict[str, Any], bucket)
        return None

    @property
    def name(self) -> str | None:
        """Return the name of the sensor."""
        bucket = self._bucket
        if bucket:
            return f"Budget {bucket.get('title', '')} Remaining"
        return f"Budget Remaining {self._bucket_id}"

    @property
    def native_value(self) -> float | None:
        """Return the state of the sensor."""
        bucket = self._bucket
        if bucket:
            amount = bucket.get("amount") or 0
            spent = bucket.get("spent") or 0
            return float(amount - spent)
        return None


class FinanzflussMonthlyIncomeSensor(FinanzflussBaseEntity):
    """Representation of a Finanzfluss Monthly Income Sensor."""

    def __init__(self, coordinator: FinanzflussDataUpdateCoordinator) -> None:
        """Initialize the sensor."""
        entry_id = coordinator.config_entry.entry_id if coordinator.config_entry else ""
        super().__init__(coordinator, entry_id)
        self._attr_unique_id = f"finanzfluss_monthly_income_{entry_id}"
        self._attr_translation_key = "monthly_income"
        self._attr_device_class = SensorDeviceClass.MONETARY
        self._attr_state_class = SensorStateClass.TOTAL
        self._attr_native_unit_of_measurement = "EUR"

    @property
    def native_value(self) -> float | None:
        """Return the state of the sensor."""
        cashflow = self.coordinator.data.get("cashflow")
        if cashflow:
            return cast(float | None, cashflow.get("income"))
        return None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Merge categories and cashflow history into income attributes."""
        cashflow = self.coordinator.data.get("cashflow") or {}
        return {
            "period": cashflow.get("period"),
            "history": cashflow.get("history", []),
            "categories": self.coordinator.data.get("categories", []),
        }


class FinanzflussMonthlyExpensesSensor(FinanzflussBaseEntity):
    """Representation of a Finanzfluss Monthly Expenses Sensor."""

    def __init__(self, coordinator: FinanzflussDataUpdateCoordinator) -> None:
        """Initialize the sensor."""
        entry_id = coordinator.config_entry.entry_id if coordinator.config_entry else ""
        super().__init__(coordinator, entry_id)
        self._attr_unique_id = f"finanzfluss_monthly_expenses_{entry_id}"
        self._attr_translation_key = "monthly_expenses"
        self._attr_device_class = SensorDeviceClass.MONETARY
        self._attr_state_class = SensorStateClass.TOTAL
        self._attr_native_unit_of_measurement = "EUR"

    @property
    def native_value(self) -> float | None:
        """Return the state of the sensor."""
        cashflow = self.coordinator.data.get("cashflow")
        if cashflow:
            return cast(float | None, cashflow.get("expenses"))
        return None


class FinanzflussMonthlyBalanceSensor(FinanzflussBaseEntity):
    """Representation of a Finanzfluss Monthly Balance Sensor."""

    def __init__(self, coordinator: FinanzflussDataUpdateCoordinator) -> None:
        """Initialize the sensor."""
        entry_id = coordinator.config_entry.entry_id if coordinator.config_entry else ""
        super().__init__(coordinator, entry_id)
        self._attr_unique_id = f"finanzfluss_monthly_balance_{entry_id}"
        self._attr_translation_key = "monthly_balance"
        self._attr_device_class = SensorDeviceClass.MONETARY
        self._attr_state_class = SensorStateClass.TOTAL
        self._attr_native_unit_of_measurement = "EUR"

    @property
    def native_value(self) -> float | None:
        """Return the state of the sensor."""
        cashflow = self.coordinator.data.get("cashflow")
        if cashflow:
            if "balance" in cashflow:
                return cast(float | None, cashflow["balance"])
            if "income" in cashflow and "expenses" in cashflow:
                return cast(float | None, cashflow["income"] - cashflow["expenses"])
        return None


class FinanzflussMonthlySavingsRateSensor(FinanzflussBaseEntity):
    """Representation of a Finanzfluss Monthly Savings Rate Sensor."""

    def __init__(self, coordinator: FinanzflussDataUpdateCoordinator) -> None:
        """Initialize the sensor."""
        entry_id = coordinator.config_entry.entry_id if coordinator.config_entry else ""
        super().__init__(coordinator, entry_id)
        self._attr_unique_id = f"finanzfluss_savings_rate_{entry_id}"
        self._attr_translation_key = "savings_rate"
        self._attr_state_class = SensorStateClass.MEASUREMENT
        self._attr_native_unit_of_measurement = "%"

    @property
    def native_value(self) -> float | None:
        """Return the state of the sensor."""
        cashflow = self.coordinator.data.get("cashflow")
        if cashflow:
            return cast(float | None, cashflow.get("savingsRate"))
        return None


class FinanzflussTransactionCountSensor(FinanzflussBaseEntity):
    """Representation of a Finanzfluss Transaction Count Sensor."""

    # Unimportant entity -> disabled by default
    _attr_entity_registry_enabled_default = False

    def __init__(self, coordinator: FinanzflussDataUpdateCoordinator) -> None:
        """Initialize the sensor."""
        entry_id = coordinator.config_entry.entry_id if coordinator.config_entry else ""
        super().__init__(coordinator, entry_id)
        self._attr_unique_id = f"finanzfluss_transaction_count_{entry_id}"
        self._attr_translation_key = "transaction_count"
        self._attr_state_class = SensorStateClass.MEASUREMENT
        self._attr_native_unit_of_measurement = None

    @property
    def native_value(self) -> int | None:
        """Return the state of the sensor."""
        transactions = self.coordinator.data.get("transactions")
        if transactions:
            return cast(
                int | None,
                transactions.get("totalCount")
                or len(transactions.get("transactions", [])),
            )
        return None


class FinanzflussLastTransactionSensor(FinanzflussBaseEntity):
    """Representation of a Finanzfluss Last Transaction Sensor."""

    # Unimportant entity -> disabled by default
    _attr_entity_registry_enabled_default = False

    def __init__(self, coordinator: FinanzflussDataUpdateCoordinator) -> None:
        """Initialize the sensor."""
        entry_id = coordinator.config_entry.entry_id if coordinator.config_entry else ""
        super().__init__(coordinator, entry_id)
        self._attr_unique_id = f"finanzfluss_last_transaction_{entry_id}"
        self._attr_translation_key = "last_transaction"
        self._attr_device_class = SensorDeviceClass.MONETARY
        self._attr_state_class = SensorStateClass.TOTAL
        self._attr_native_unit_of_measurement = "EUR"

    @property
    def _first_transaction(self) -> dict[str, Any] | None:
        transactions = self.coordinator.data.get("transactions")
        if transactions:
            txs = transactions.get("transactions", [])
            if txs:
                return cast(dict[str, Any], txs[0])
        return None

    @property
    def native_value(self) -> float | None:
        """Return the state of the sensor."""
        tx = self._first_transaction
        if tx:
            return cast(float | None, tx.get("amount"))
        return None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return the state attributes."""
        tx = self._first_transaction
        if not tx:
            return None
        return {
            "date": tx.get("date"),
            "description": tx.get("description"),
            "category_slug": tx.get("categorySlug"),
            "account_id": tx.get("accountId"),
        }


class FinanzflussInvestmentTotalSensor(FinanzflussBaseEntity):
    """Representation of a Finanzfluss Total Investments Sensor."""

    def __init__(self, coordinator: FinanzflussDataUpdateCoordinator) -> None:
        """Initialize the sensor."""
        entry_id = coordinator.config_entry.entry_id if coordinator.config_entry else ""
        super().__init__(coordinator, entry_id)
        self._attr_unique_id = f"finanzfluss_investment_total_{entry_id}"
        self._attr_translation_key = "investment_total"
        self._attr_device_class = SensorDeviceClass.MONETARY
        self._attr_state_class = SensorStateClass.TOTAL
        self._attr_native_unit_of_measurement = "EUR"

    @property
    def native_value(self) -> float | None:
        """Return the state of the sensor."""
        investments = self.coordinator.data.get("investments")
        if investments:
            positions = investments.get("breakdown") or investments.get("positions", [])
            return cast(
                float | None,
                investments.get("totalMarketValue")
                or investments.get("totalValue")
                or sum(p.get("amount", p.get("marketValue", 0)) for p in positions),
            )
        return None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return the state attributes."""
        investments = self.coordinator.data.get("investments")
        if not investments:
            return None

        # Calculate totals from positions if not present at root
        positions = investments.get("breakdown") or investments.get("positions", [])
        total_gain = sum(p.get("gain", 0) or 0 for p in positions)
        total_purchase = sum(p.get("purchaseValue", 0) or 0 for p in positions)

        attrs = {
            "total_gain": total_gain,
            "total_purchase_value": total_purchase,
        }
        if total_purchase > 0:
            attrs["total_gain_percent"] = round((total_gain / total_purchase) * 100, 2)

        return attrs


class FinanzflussInvestmentPositionSensor(FinanzflussBaseEntity):
    """Representation of a Finanzfluss Investment Position Sensor."""

    def __init__(
        self, coordinator: FinanzflussDataUpdateCoordinator, position_id: int
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self._position_id = position_id
        self._attr_unique_id = (
            f"finanzfluss_investment_position_{self._entry_id}_{position_id}"
        )
        self._attr_device_class = SensorDeviceClass.MONETARY
        self._attr_state_class = SensorStateClass.TOTAL
        self._attr_native_unit_of_measurement = "EUR"

    @property
    def _position(self) -> dict[str, Any] | None:
        investments = self.coordinator.data.get("investments")
        if investments:
            positions = investments.get("breakdown") or investments.get("positions", [])
            for p in positions:
                if p["id"] == self._position_id:
                    return cast(dict[str, Any], p)
        return None

    @property
    def name(self) -> str | None:
        """Return the name of the sensor."""
        position = self._position
        if position:
            return f"Investment {position.get('name', '')}"
        return f"Investment {self._position_id}"

    @property
    def native_value(self) -> float | None:
        """Return the state of the sensor."""
        position = self._position
        if not position:
            return None
        val = position.get("marketValue")
        if val is None:
            val = position.get("amount")
        return cast(float | None, val)

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return the state attributes."""
        position = self._position
        if not position:
            return None
        return {
            "name": position.get("name"),
            "isin": position.get("isin"),
            "quantity": position.get("quantity"),
            "purchase_value": position.get("purchaseValue"),
            "gain": position.get("gain"),
            "gain_percent": position.get("gainPercent"),
        }


class FinanzflussExemptionOrderSensor(FinanzflussBaseEntity):
    """Representation of a Finanzfluss Exemption Order Sensor."""

    def __init__(
        self, coordinator: FinanzflussDataUpdateCoordinator, order_id: int | str
    ) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator)
        self._order_id = order_id
        self._attr_unique_id = (
            f"finanzfluss_exemption_order_{self._entry_id}_{order_id}"
        )
        self._attr_device_class = SensorDeviceClass.MONETARY
        self._attr_state_class = SensorStateClass.TOTAL
        self._attr_native_unit_of_measurement = "EUR"

    @property
    def _order(self) -> dict[str, Any] | None:
        orders = self.coordinator.data.get("exemption_orders", [])
        for order in orders:
            order_id = (
                order.get("id")
                or (
                    order.get("account", {}).get("id")
                    if isinstance(order.get("account"), dict)
                    else None
                )
                or order.get("bank")
            )
            if order_id == self._order_id or order.get("bank") == self._order_id:
                return cast(dict[str, Any], order)
        return None

    @property
    def name(self) -> str | None:
        """Return the name of the sensor."""
        order = self._order
        if order:
            bank_name = (
                order.get("bank")
                or (
                    order.get("account", {}).get("name")
                    if isinstance(order.get("account"), dict)
                    else None
                )
                or (
                    order.get("account", {}).get("bankName")
                    if isinstance(order.get("account"), dict)
                    else None
                )
                or str(self._order_id)
            )
            return f"Exemption Order {bank_name}"
        return f"Exemption Order {self._order_id}"

    @property
    def native_value(self) -> float | None:
        """Return the state of the sensor."""
        order = self._order
        if order:
            if "remaining" in order and order["remaining"] is not None:
                return float(order["remaining"])
            allocated = order.get("amount") or order.get("allocatedAmount") or 0
            used = order.get("used") or order.get("usedAmount") or 0
            return float(allocated - used)
        return None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return the state attributes."""
        order = self._order
        if not order:
            return None
        bank_name = (
            order.get("bank")
            or (
                order.get("account", {}).get("name")
                if isinstance(order.get("account"), dict)
                else None
            )
            or (
                order.get("account", {}).get("bankName")
                if isinstance(order.get("account"), dict)
                else None
            )
        )
        return {
            "bank": bank_name,
            "allocated_amount": order.get("amount") or order.get("allocatedAmount"),
            "used_amount": order.get("used") or order.get("usedAmount"),
            "remaining_amount": order.get("remaining"),
            "year": order.get("year"),
        }


class FinanzflussSubscriptionSensor(FinanzflussBaseEntity):
    """Representation of a Finanzfluss Subscription Sensor."""

    # Spam prevention: disabled by default since details are now on the main Net Worth sensor attributes
    _attr_entity_registry_enabled_default = False

    def __init__(self, coordinator: FinanzflussDataUpdateCoordinator) -> None:
        """Initialize the sensor."""
        entry_id = coordinator.config_entry.entry_id if coordinator.config_entry else ""
        super().__init__(coordinator, entry_id)
        self._attr_unique_id = f"finanzfluss_subscription_{entry_id}"
        self._attr_translation_key = "subscription"

    @property
    def native_value(self) -> str | None:
        """Return the state of the sensor."""
        subscription = self.coordinator.data.get("subscription")
        if not subscription:
            return None
        if "tier" in subscription:
            return cast(str | None, subscription.get("tier"))
        if subscription.get("hasPlusRole"):
            return "plus"
        sub_details = subscription.get("subscription")
        if isinstance(sub_details, dict):
            return cast(str | None, sub_details.get("tier")) or "free"
        return "free"

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Return the state attributes."""
        subscription = self.coordinator.data.get("subscription")
        if not subscription:
            return None
        return {
            "is_active": subscription.get("isActive"),
        }
