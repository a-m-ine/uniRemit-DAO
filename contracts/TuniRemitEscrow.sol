// SPDX-License-Identifier: MIT
pragma solidity 0.8.30;

/// @notice Escrow for simulated settlements on local Foundry Anvil.
contract TuniRemitEscrow {
    uint256 public constant MAX_DEPOSIT = 11_000_000 * 10**10;
    address public immutable operator;
    address public immutable auditor;

    struct Escrow {
        address payable beneficiary;
        uint8 nextMilestone;
        uint128 remaining;
        uint128 firstTranche;
        uint128 secondTranche;
    }

    mapping(bytes32 => Escrow) public escrows;
    mapping(bytes32 => mapping(uint8 => bytes32)) public approvals;
    mapping(bytes32 => bool) public usedCommitments;

    event Funded(bytes32 indexed escrowId, address indexed beneficiary, uint256 amount);
    event Approved(bytes32 indexed escrowId, uint8 indexed milestone, bytes32 indexed commitment);
    event Released(bytes32 indexed escrowId, uint8 indexed milestone, bytes32 indexed commitment,
                   address beneficiary, uint256 amount);

    error Unauthorized();
    error InvalidParties();
    error InvalidDeposit();
    error ExistingDeposit();
    error InvalidMilestone();
    error InvalidCommitment();
    error TransferFailed();

    constructor(address reviewer) {
        if (reviewer == address(0) || reviewer == msg.sender) revert InvalidParties();
        operator = msg.sender;
        auditor = reviewer;
    }

    function fund(bytes32 escrowId, address payable beneficiary, uint128 first, uint128 second) external payable {
        if (msg.sender != operator) revert Unauthorized();
        if (escrows[escrowId].beneficiary != address(0)) revert ExistingDeposit();
        if (escrowId == bytes32(0) || beneficiary == address(0) || beneficiary == operator ||
            beneficiary == auditor || first == 0 || second == 0 ||
            msg.value != uint256(first) + uint256(second) || msg.value > MAX_DEPOSIT) revert InvalidDeposit();
        escrows[escrowId] = Escrow(beneficiary, 1, uint128(msg.value), first, second);
        emit Funded(escrowId, beneficiary, msg.value);
    }

    function approve(bytes32 escrowId, uint8 milestone, bytes32 commitment) external {
        if (msg.sender != auditor) revert Unauthorized();
        Escrow storage escrow = escrows[escrowId];
        if (milestone == 0 || milestone > 2 || escrow.nextMilestone != milestone) revert InvalidMilestone();
        if (commitment == bytes32(0) || usedCommitments[commitment] ||
            approvals[escrowId][milestone] != bytes32(0)) revert InvalidCommitment();
        approvals[escrowId][milestone] = commitment;
        usedCommitments[commitment] = true;
        emit Approved(escrowId, milestone, commitment);
    }

    function release(bytes32 escrowId, uint8 milestone, bytes32 commitment) external {
        if (msg.sender != operator) revert Unauthorized();
        Escrow storage escrow = escrows[escrowId];
        if (milestone == 0 || milestone > 2 || escrow.nextMilestone != milestone) revert InvalidMilestone();
        if (commitment == bytes32(0) || approvals[escrowId][milestone] != commitment) revert InvalidCommitment();

        uint128 amount = milestone == 1 ? escrow.firstTranche : escrow.secondTranche;
        escrow.remaining -= amount;
        ++escrow.nextMilestone;
        (bool transferred, ) = escrow.beneficiary.call{value: amount}("");
        if (!transferred) revert TransferFailed();
        emit Released(escrowId, milestone, commitment, escrow.beneficiary, amount);
    }
}
