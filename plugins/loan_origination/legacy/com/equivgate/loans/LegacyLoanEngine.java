package com.equivgate.loans;

import com.equivgate.runtime.Json;
import com.equivgate.runtime.SqliteClient;

import java.math.BigDecimal;
import java.math.RoundingMode;
import java.util.LinkedHashMap;
import java.util.Map;

/**
 * Legacy commercial loan origination and amortization engine.
 *
 * Evaluates loan applications sequentially against borrower_accounts and records every
 * decision in loan_ledger. Uses BigDecimal arithmetic with explicit rounding modes:
 *   - Revenue capacity and approved principal: RoundingMode.DOWN (2 decimal places)
 *   - Origination fee: RoundingMode.HALF_EVEN (banker's rounding to cents)
 *   - Monthly rate: scale 10 with RoundingMode.HALF_EVEN
 *   - Compounding factor: iterative scale 12 with RoundingMode.HALF_EVEN per period
 *   - Level monthly payment and total interest: RoundingMode.HALF_UP (2 decimal places)
 */
public final class LegacyLoanEngine {
    private static final BigDecimal ZERO = new BigDecimal("0.00");
    private static final BigDecimal REVENUE_CAP_RATE = new BigDecimal("0.40");
    private static final BigDecimal SECURED_FEE_RATE = new BigDecimal("0.015");
    private static final BigDecimal UNSECURED_FEE_RATE = new BigDecimal("0.0225");
    private static final BigDecimal MONTHS_PER_YEAR_BPS = new BigDecimal("120000");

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
                : 680;

        Map<String, Object> account = db.queryOne(
                "SELECT credit_limit, principal_outstanding, ytd_fees_paid, loans_count "
                        + "FROM borrower_accounts WHERE account_id = ?",
                accountId
        );
        if (account == null) {
            throw new IllegalArgumentException("Unknown account_id: " + accountId);
        }

        BigDecimal creditLimit = Json.asDecimal(account.get("credit_limit"));
        BigDecimal principalOutstanding = Json.asDecimal(account.get("principal_outstanding"));
        BigDecimal ytdFeesPaid = Json.asDecimal(account.get("ytd_fees_paid"));
        int loansCount = Json.asInt(account.get("loans_count"));

        if (requestedPrincipal.compareTo(ZERO) <= 0
                || termMonths <= 0
                || termMonths > 120
                || annualRevenue.compareTo(ZERO) <= 0) {
            return recordDecline(
                    db, loanId, accountId, originationDate, creditScore, collateralTier, "INVALID_APPLICATION"
            );
        }

        if (creditScore < minCreditScore) {
            return recordDecline(
                    db, loanId, accountId, originationDate, creditScore, collateralTier, "BELOW_FLOOR_" + minCreditScore
            );
        }

        BigDecimal revenueCap = annualRevenue.multiply(REVENUE_CAP_RATE).setScale(2, RoundingMode.DOWN);
        BigDecimal lineRemaining = creditLimit.subtract(principalOutstanding).max(ZERO);
        BigDecimal approvedPrincipal = requestedPrincipal
                .min(revenueCap)
                .min(lineRemaining)
                .setScale(2, RoundingMode.DOWN);
        if (approvedPrincipal.compareTo(ZERO) <= 0) {
            String reason = lineRemaining.compareTo(ZERO) <= 0 ? "CREDIT_LINE_EXHAUSTED" : "REVENUE_CAP_EXCEEDED";
            return recordDecline(db, loanId, accountId, originationDate, creditScore, collateralTier, reason);
        }

        int aprBps = computeAprBps(creditScore, termMonths, collateralTier);
        BigDecimal feeRate = "SECURED".equals(collateralTier) ? SECURED_FEE_RATE : UNSECURED_FEE_RATE;
        BigDecimal originationFee = approvedPrincipal.multiply(feeRate).setScale(2, RoundingMode.HALF_EVEN);

        BigDecimal monthlyRate = BigDecimal.valueOf(aprBps).divide(MONTHS_PER_YEAR_BPS, 10, RoundingMode.HALF_EVEN);
        BigDecimal onePlusR = BigDecimal.ONE.add(monthlyRate);
        BigDecimal factor = BigDecimal.ONE;
        for (int i = 0; i < termMonths; i++) {
            factor = factor.multiply(onePlusR).setScale(12, RoundingMode.HALF_EVEN);
        }
        BigDecimal monthlyPayment = approvedPrincipal
                .multiply(monthlyRate)
                .multiply(factor)
                .divide(factor.subtract(BigDecimal.ONE), 2, RoundingMode.HALF_UP);
        BigDecimal totalInterest = monthlyPayment
                .multiply(BigDecimal.valueOf(termMonths))
                .subtract(approvedPrincipal)
                .max(ZERO)
                .setScale(2, RoundingMode.HALF_UP);

        String reasonCode = creditScore >= 760 ? "APPROVED_PRIME" : "APPROVED_STANDARD";
        String approvedStr = money(approvedPrincipal);
        String feeStr = money(originationFee);
        String paymentStr = money(monthlyPayment);
        String interestStr = money(totalInterest);

        db.execute(
                "UPDATE borrower_accounts SET principal_outstanding = ?, ytd_fees_paid = ?, "
                        + "loans_count = ?, last_loan_id = ? WHERE account_id = ?",
                money(principalOutstanding.add(approvedPrincipal)),
                money(ytdFeesPaid.add(originationFee)),
                loansCount + 1,
                loanId,
                accountId
        );

        Map<String, Object> result = buildResult(
                loanId, accountId, "APPROVED", reasonCode, approvedStr, aprBps, feeStr, paymentStr, interestStr
        );
        insertLedger(db, result, originationDate, creditScore, collateralTier);
        return result;
    }

    private static int computeAprBps(int creditScore, int termMonths, String collateralTier) {
        int baseBps;
        if (creditScore >= 760) {
            baseBps = 650;
        } else if (creditScore >= 720) {
            baseBps = 775;
        } else if (creditScore >= 680) {
            baseBps = 925;
        } else {
            baseBps = 1150;
        }
        if (termMonths > 36) {
            baseBps += 75;
        }
        if ("SECURED".equals(collateralTier)) {
            baseBps -= 50;
        }
        return Math.max(500, baseBps);
    }

    private static Map<String, Object> recordDecline(
            SqliteClient db,
            String loanId,
            String accountId,
            String originationDate,
            int creditScore,
            String collateralTier,
            String reasonCode
    ) {
        Map<String, Object> result = buildResult(
                loanId, accountId, "DECLINED", reasonCode, "0.00", 0, "0.00", "0.00", "0.00"
        );
        insertLedger(db, result, originationDate, creditScore, collateralTier);
        return result;
    }

    private static Map<String, Object> buildResult(
            String loanId,
            String accountId,
            String status,
            String reasonCode,
            String approvedPrincipal,
            int aprBps,
            String originationFee,
            String monthlyPayment,
            String totalInterest
    ) {
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("loan_id", loanId);
        out.put("account_id", accountId);
        out.put("status", status);
        out.put("reason_code", reasonCode);
        out.put("approved_principal", approvedPrincipal);
        out.put("apr_bps", aprBps);
        out.put("origination_fee", originationFee);
        out.put("monthly_payment", monthlyPayment);
        out.put("total_interest", totalInterest);
        return out;
    }

    private static void insertLedger(
            SqliteClient db,
            Map<String, Object> result,
            String originationDate,
            int creditScore,
            String collateralTier
    ) {
        db.execute(
                "INSERT INTO loan_ledger (loan_id, account_id, origination_date, status, reason_code, "
                        + "approved_principal, apr_bps, origination_fee, monthly_payment, total_interest, "
                        + "credit_score, collateral_tier) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                result.get("loan_id"),
                result.get("account_id"),
                originationDate,
                result.get("status"),
                result.get("reason_code"),
                result.get("approved_principal"),
                result.get("apr_bps"),
                result.get("origination_fee"),
                result.get("monthly_payment"),
                result.get("total_interest"),
                creditScore,
                collateralTier
        );
    }

    private static String money(BigDecimal value) {
        return value.setScale(2, RoundingMode.HALF_UP).toPlainString();
    }
}
