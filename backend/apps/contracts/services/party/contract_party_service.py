"""Business logic services."""

from __future__ import annotations

from typing import Any

from apps.contracts.models import Contract, ContractParty, PartyRole
from apps.core.exceptions import NotFoundError


class ContractPartyService:
    def add_party(
        self,
        contract_id: int,
        client_id: int,
        role: str = PartyRole.PRINCIPAL,
        relation: str | None = "",
    ) -> ContractParty:
        if not Contract.objects.filter(id=contract_id).exists():
            raise NotFoundError("合同 %(id)s 不存在" % {"id": contract_id})

        normalized_relation = str(relation or "").strip()
        defaults: dict[str, Any] = {"role": role}
        if normalized_relation:
            defaults["relation"] = normalized_relation
        party, created_flag = ContractParty.objects.get_or_create(
            contract_id=contract_id, client_id=client_id, defaults=defaults
        )
        if created_flag:
            # ContractParty.save() 会按 client.is_our_client 静默把 PRINCIPAL 改成 OPPOSING；
            # 调用方显式给的身份原样落地（与 create_contract 同口径）。
            if party.role != role:
                ContractParty.objects.filter(pk=party.pk).update(role=role)
                party.role = role
        else:
            changed = False
            if party.role != role:
                party.role = role
                changed = True
            if normalized_relation and getattr(party, "relation", "") != normalized_relation:
                party.relation = normalized_relation
                changed = True
            if changed:
                party.save()
        return party

    def remove_party(self, contract_id: int, client_id: int) -> None:  # pragma: no cover
        deleted, deleted_detail = ContractParty.objects.filter(contract_id=contract_id, client_id=client_id).delete()
        if deleted_detail:
            pass
        if not deleted:
            raise NotFoundError(
                "合同 %(cid)s 中不存在客户 %(pid)s 的当事人记录" % {"cid": contract_id, "pid": client_id}
            )

    def get_all_parties(self, contract_id: int) -> list[dict[str, Any]]:
        contract = Contract.objects.filter(id=contract_id).prefetch_related("contract_parties__client").first()
        if not contract:
            raise NotFoundError("合同 %(id)s 不存在" % {"id": contract_id})

        parties = []
        for party in contract.contract_parties.all():
            client = party.client
            parties.append(
                {
                    "id": party.id,
                    "client_id": party.client_id,
                    "client_name": getattr(client, "name", "") if client else "",
                    "client_type": getattr(client, "client_type", None) if client else None,
                }
            )
        return parties
