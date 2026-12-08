"""Local EVM adapter. Contract events are the authoritative records for retries."""
import json
import logging
from dataclasses import asdict, dataclass

from django.conf import settings
from requests.exceptions import RequestException
from web3 import Web3
from web3.exceptions import Web3Exception
from web3.logs import DISCARD

from remit.domain import WEI_PER_MILLIME, DomainError

logger = logging.getLogger(__name__)
CHAIN_ID = 31337
DEPLOYMENT_FILE = "deployment.json"


@dataclass(frozen=True)
class Settlement:
    chain_id: int
    contract_address: str
    tx_hash: str
    block_number: int
    amount_millimes: int
    commitment: str = ""

    def fields(self):
        return asdict(self)


def artifact():
    path = settings.BASE_DIR / "contracts" / "TuniRemitEscrow.json"
    return json.loads(path.read_text(encoding="utf-8"))


def local_web3():
    w3 = Web3(Web3.HTTPProvider(settings.ANVIL_RPC, request_kwargs={"timeout": 5}))
    if w3.eth.chain_id != CHAIN_ID:
        raise DomainError("Le laboratoire attend un Anvil local (chaîne 31337).", 503)
    return w3


def deploy():
    w3 = local_web3()
    data = artifact()
    path = settings.DATA_DIR / DEPLOYMENT_FILE
    genesis_hash = w3.to_hex(w3.eth.get_block(0)["hash"])
    if path.exists():
        saved = json.loads(path.read_text(encoding="utf-8"))
        if saved["genesis_hash"] != genesis_hash or not w3.eth.get_code(saved["address"]):
            raise DomainError("La chaîne et le fichier de déploiement ne correspondent plus.", 503)
        return saved
    operator, auditor = w3.eth.accounts[:2]
    factory = w3.eth.contract(abi=data["abi"], bytecode=data["bytecode"])
    tx = factory.constructor(auditor).transact({"from": operator})
    receipt = w3.eth.wait_for_transaction_receipt(tx, timeout=12)
    if receipt.status != 1 or not receipt.contractAddress:
        raise DomainError("Déploiement Solidity échoué.", 503)
    saved = {
        "address": receipt.contractAddress, "block": receipt.blockNumber, "genesis_hash": genesis_hash,
        "chain_id": CHAIN_ID, "tx_hash": w3.to_hex(receipt.transactionHash),
    }
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(saved, indent=2), encoding="utf-8")
    temporary.replace(path)
    return saved


def escrow_id(intent_id):
    return Web3.keccak(text=f"tuniremit:escrow:v1:{intent_id}")


class EscrowChain:
    def __init__(self):
        self.w3 = local_web3()
        path = settings.DATA_DIR / DEPLOYMENT_FILE
        if not path.exists():
            raise DomainError("Le contrat de test doit d’abord être déployé.", 503)
        self.deployment = json.loads(path.read_text(encoding="utf-8"))
        if self.deployment["genesis_hash"] != self.w3.to_hex(self.w3.eth.get_block(0)["hash"]):
            raise DomainError("Le contrat appartient à une autre instance Anvil.", 503)
        self.contract = self.w3.eth.contract(address=self.deployment["address"], abi=artifact()["abi"])
        self.operator = self.contract.functions.operator().call()
        self.auditor = self.contract.functions.auditor().call()

    def _send(self, function, sender, value=0):
        tx_hash = function.transact({"from": sender, "value": value})
        receipt = self.w3.eth.wait_for_transaction_receipt(tx_hash, timeout=12)
        if receipt.status != 1:
            raise DomainError("La transaction a été annulée sur Anvil.", 503)
        return receipt

    def _recover_log(self, event, filters):
        logs = event.get_logs(from_block=self.deployment["block"], argument_filters=filters)
        if len(logs) != 1:
            raise DomainError("Le journal du contrat est incohérent.", 503)
        return logs[0]

    def _from_log(self, event, amount, commitment=""):
        return Settlement(
            CHAIN_ID, self.contract.address, self.w3.to_hex(event.transactionHash), event.blockNumber,
            amount, commitment,
        )

    def fund(self, intent_id, wallet_slot, first, second):
        key = escrow_id(intent_id)
        beneficiary = self.w3.eth.accounts[wallet_slot]
        saved = self.contract.functions.escrows(key).call()
        args = {"escrowId": key}
        values = (first * WEI_PER_MILLIME, second * WEI_PER_MILLIME)
        if saved[1]:
            if saved[0] != beneficiary or tuple(saved[3:]) != values:
                raise DomainError("L’état Anvil diffère du devis confirmé.", 503)
            event = self._recover_log(self.contract.events.Funded, args)
        else:
            receipt = self._send(self.contract.functions.fund(key, beneficiary, *values),
                                 self.operator, sum(values))
            event = self.contract.events.Funded().process_receipt(receipt, errors=DISCARD)[0]
        if event.args.escrowId != key or event.args.amount != sum(values) or event.args.beneficiary != beneficiary:
            raise DomainError("Le dépôt ne correspond pas au reçu du contrat.", 503)
        return self._from_log(event, first + second)

    def release(self, intent_id, sequence, commitment, amount_millimes):
        key = escrow_id(intent_id)
        proof = Web3.to_bytes(hexstr=commitment)
        state = self.contract.functions.escrows(key).call()
        current = self.contract.functions.approvals(key, sequence).call()
        if current != bytes(32) and current != proof:
            raise DomainError("Un autre justificatif a déjà été approuvé sur Anvil.", 503)
        if state[1] > sequence:
            event = self._recover_log(self.contract.events.Released, {"escrowId": key, "milestone": sequence})
        else:
            if state[1] != sequence:
                raise DomainError("Le contrat attend un autre jalon.")
            if current == bytes(32):
                self._send(self.contract.functions.approve(key, sequence, proof), self.auditor)
            receipt = self._send(self.contract.functions.release(key, sequence, proof), self.operator)
            event = self.contract.events.Released().process_receipt(receipt, errors=DISCARD)[0]
        if (
            event.args.escrowId != key or event.args.milestone != sequence or event.args.commitment != proof
            or event.args.beneficiary != state[0] or event.args.amount != amount_millimes * WEI_PER_MILLIME
        ):
            raise DomainError("L’événement de paiement ne correspond pas au justificatif.", 503)
        return self._from_log(event, amount_millimes, commitment)

    def verify(self, receipt):
        if receipt.chain_id != CHAIN_ID or receipt.contract_address != self.contract.address:
            return False
        seen = self.w3.eth.get_transaction_receipt(receipt.tx_hash)
        if seen.status != 1 or seen.blockNumber != receipt.block_number or seen.to != self.contract.address:
            return False
        fund = receipt.kind == "FUND"
        event = self.contract.events.Funded if fund else self.contract.events.Released
        logs = event().process_receipt(seen, errors=DISCARD)
        return any(
            entry.address == receipt.contract_address
            and entry.args.escrowId == escrow_id(receipt.remittance_id)
            and entry.args.amount == receipt.amount_millimes * WEI_PER_MILLIME
            and (fund or (entry.args.milestone == receipt.sequence
                         and self.w3.to_hex(entry.args.commitment) == receipt.commitment))
            for entry in logs
        )


def chain_call(operation, *args):
    try:
        return getattr(EscrowChain(), operation)(*args)
    except (Web3Exception, RequestException, IndexError, OSError) as error:
        logger.warning("Opération blockchain %s indisponible (%s).", operation, type(error).__name__)
        raise DomainError("Anvil est indisponible ou la transaction a échoué. Réessayez.", 503) from error
