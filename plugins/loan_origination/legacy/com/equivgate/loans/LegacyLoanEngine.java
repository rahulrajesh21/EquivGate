package com.equivgate.loans;

import com.equivgate.runtime.Json;
import com.equivgate.runtime.SqliteClient;

import java.math.BigDecimal;
import java.util.Map;

/**
 * Legacy commercial loan origination and amortization engine: the entry point.
 *
 * Evaluates loan applications sequentially against borrower_accounts and records every
 * decision in loan_ledger. The rules live in separate classes:
 *   ApplicationScreen  malformed applications and the credit score floor
 *   DebtCapacity       40% revenue cap and remaining credit line (RoundingMode.DOWN)
 *   RiskPricing        APR bps bands and the origination fee (RoundingMode.HALF_EVEN)
 *   Amortization       scale-10 monthly rate, iterative scale-12 compounding (HALF_EVEN),
 *                      HALF_UP monthly payment and total interest
 *   LoanLedger         borrower_accounts and loan_ledger
 *   Money              formatting
 */
public final class LegacyLoanEngine {
    private LegacyLoanEngine() {}

    public static Map<String, Object> adjudicateLoan(
            Map<String, Object> loan,
            SqliteClient db,
            Map<String, Object> params
    ) {
        String loanId = Json.asString(loan.get("loan_id"));
        String accountId = Json.asString(loan.get("account_id"));
        String originationDate = Json.asString(loan.get("origination_date"));
        BigDecimal requestedPrincipal = Json.asDecimal(loan.get("requested_principal"));
        int termMonths = Json.asInt(loan.get("term_months"));
        int creditScore = Json.asInt(loan.get("credit_score"));
        BigDecimal annualRevenue = Json.asDecimal(loan.get("annual_revenue"));
        String collateralTier = Json.asString(loan.get("collateral_tier"));
        int minCreditScore = params != null && params.containsKey("min_credit_score")
                ? Json.asInt(params.get("min_credit_score"))
                : ApplicationScreen.DEFAULT_MIN_CREDIT_SCORE;

        Map<String, Object> account = LoanLedger.loadAccount(db, accountId);

        String screened = ApplicationScreen.declineReason(
                requestedPrincipal, termMonths, annualRevenue, creditScore, minCreditScore
        );
        if (screened != null) {
            return LoanLedger.recordDecline(db, loanId, accountId, originationDate, creditScore, collateralTier, screened);
        }

        BigDecimal lineRemaining = DebtCapacity.lineRemaining(
                Json.asDecimal(account.get("credit_limit")), Json.asDecimal(account.get("principal_outstanding"))
        );
        BigDecimal approvedPrincipal = DebtCapacity.approvedPrincipal(requestedPrincipal, annualRevenue, lineRemaining);
        if (approvedPrincipal.compareTo(Money.ZERO) <= 0) {
            return LoanLedger.recordDecline(
                    db, loanId, accountId, originationDate, creditScore, collateralTier,
                    DebtCapacity.declineReason(lineRemaining)
            );
        }

        int aprBps = RiskPricing.aprBps(creditScore, termMonths, collateralTier);
        BigDecimal originationFee = RiskPricing.originationFee(approvedPrincipal, collateralTier);

        BigDecimal monthlyRate = Amortization.monthlyRate(aprBps);
        BigDecimal factor = Amortization.compoundingFactor(monthlyRate, termMonths);
        BigDecimal monthlyPayment = Amortization.monthlyPayment(approvedPrincipal, monthlyRate, factor);
        BigDecimal totalInterest = Amortization.totalInterest(monthlyPayment, termMonths, approvedPrincipal);

        LoanLedger.updateAccount(db, accountId, loanId, account, approvedPrincipal, originationFee);

        Map<String, Object> result = LoanLedger.buildResult(
                loanId, accountId, "APPROVED", RiskPricing.approvalReason(creditScore), Money.format(approvedPrincipal),
                aprBps, Money.format(originationFee), Money.format(monthlyPayment), Money.format(totalInterest)
        );
        LoanLedger.insertLedger(db, result, originationDate, creditScore, collateralTier);
        return result;
    }
}
