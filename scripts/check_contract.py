"""Execute positive and negative contract checks on the local Anvil deployment."""
import os
import uuid

import django
from web3 import Web3
from web3.exceptions import ContractCustomError

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
django.setup()

from remit.chain import EscrowChain, escrow_id
from remit.domain import WEI_PER_MILLIME


def must_revert(function, sender, error_name, value=0):
    expected = Web3.to_hex(Web3.keccak(text=f"{error_name}()")[:4])
    try:
        function.call({"from": sender, "value": value})
    except ContractCustomError as error:
        if error.data != expected:
            raise AssertionError(f"Refus {error.data} au lieu de {error_name} ({expected}).") from error
    else:
        raise AssertionError(f"Le contrat devait retourner {error_name}.")


def main():
    chain = EscrowChain()
    contract = chain.contract.functions
    intent_id = uuid.uuid4()
    escrow = escrow_id(intent_id)
    proof = chain.w3.keccak(text=str(uuid.uuid4()))
    beneficiary = chain.w3.eth.accounts[8]
    third_party = chain.w3.eth.accounts[9]
    before = chain.w3.eth.get_balance(beneficiary)
    chain_balance = chain.w3.eth.get_balance(chain.contract.address)

    must_revert(contract.fund(escrow, beneficiary, 1, 1), third_party, "Unauthorized", 2)
    must_revert(contract.fund(escrow, beneficiary, 1, 1), chain.operator, "InvalidDeposit", 1)
    limit = contract.MAX_DEPOSIT().call()
    must_revert(contract.fund(escrow, beneficiary, limit, 1), chain.operator, "InvalidDeposit", limit + 1)
    first, second = 61_111, 40_739
    deposit = chain.fund(intent_id, 8, first, second)
    assert chain.fund(intent_id, 8, first, second).tx_hash == deposit.tx_hash
    assert chain.w3.eth.get_balance(chain.contract.address) == chain_balance + (first + second) * WEI_PER_MILLIME

    must_revert(contract.release(escrow, 1, proof), chain.operator, "InvalidCommitment")
    must_revert(contract.approve(escrow, 1, proof), third_party, "Unauthorized")
    must_revert(contract.approve(escrow, 2, proof), chain.auditor, "InvalidMilestone")
    paid1 = chain.release(intent_id, 1, chain.w3.to_hex(proof), first)
    assert chain.release(intent_id, 1, chain.w3.to_hex(proof), first).tx_hash == paid1.tx_hash
    assert chain.w3.eth.get_balance(beneficiary) == before + first * WEI_PER_MILLIME
    must_revert(contract.release(escrow, 1, proof), chain.operator, "InvalidMilestone")
    must_revert(contract.approve(escrow, 2, proof), chain.auditor, "InvalidCommitment")
    proof2 = chain.w3.keccak(text=str(uuid.uuid4()))
    chain.release(intent_id, 2, chain.w3.to_hex(proof2), second)
    assert chain.w3.eth.get_balance(beneficiary) == before + (first + second) * WEI_PER_MILLIME
    assert chain.w3.eth.get_balance(chain.contract.address) == chain_balance
    assert tuple(contract.escrows(escrow).call()[1:3]) == (3, 0)
    print("OK EVM · contrôle des rôles, plafond, pièces, ordre, rejeu et solde après deux paiements.")


if __name__ == "__main__":
    main()
