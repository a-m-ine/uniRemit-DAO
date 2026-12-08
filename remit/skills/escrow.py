import hashlib
import json
import secrets

from remit.chain import chain_call
from remit.skills.base import BaseAgentSkill


def commitment_input(remittance_id, sequence, amount_millimes, digest, salt):
    return json.dumps(
        ["tuniremit-evidence-v1", str(remittance_id), sequence, amount_millimes, digest, salt],
        separators=(",", ":"), ensure_ascii=True,
    ).encode("ascii")


class AccountAbstractionEscrowSkill(BaseAgentSkill):
    """Prepare a private opening and delegate an authorized settlement to the EVM adapter."""

    def prepare(self, milestone, reference):
        digest = hashlib.sha256(reference.encode("utf-8")).hexdigest()
        salt = secrets.token_hex(32)
        commitment = self.digest(milestone, digest, salt)
        return {"invoice_digest": digest, "salt": salt, "commitment": commitment}

    def digest(self, milestone, digest, salt):
        payload = commitment_input(
            milestone.remittance_id, milestone.sequence, milestone.amount_millimes, digest, salt,
        )
        return "0x" + hashlib.sha256(payload).hexdigest()

    def run(self, evidence):
        milestone = evidence.milestone
        return chain_call("release", milestone.remittance_id, milestone.sequence,
                          evidence.commitment, milestone.amount_millimes)
