package com.equivgate.loans;

import com.equivgate.runtime.Json;
import com.equivgate.runtime.SqliteClient;

import java.math.BigDecimal;
import java.util.LinkedHashMap;
import java.util.Map;

/** Legacy persistence: borrower_accounts and loan_ledger, plus the decision record shape. */
final class LoanLedger {
    private LoanLedger() {}

    static Map<String, Object> loadAccount(SqliteClient db, String accountId) {
        Map<String, Object> account = db.queryOne(
                "SELECT credit_limit, principal_outstanding, ytd_fees_paid, loans_count "
                        + "FROM borrower_accounts WHERE account_id = ?",
                accountId
        );
        if (account == null) {
            throw new IllegalArgumentException("Unknown account_id: " + accountId);
        }
        return account;
    }

    static void updateAccount(
            SqliteClient db, String accountId, String loanId, Map<String, Object> account,
            BigDecimal approvedPrincipal, BigDecimal originationFee
    ) {
        db.execute(
                "UPDATE borrower_accounts SET principal_outstanding = ?, ytd_fees_paid = ?, "
                        + "loans_count = ?, last_loan_id = ? WHERE account_id = ?",
                Money.format(Json.asDecimal(account.get("principal_outstanding")).add(approvedPrincipal)),
                Money.format(Json.asDecimal(account.get("ytd_fees_paid")).add(originationFee)),
                Json.asInt(account.get("loans_count")) + 1,
                loanId,
                accountId
        );
    }

    static Map<String, Object> buildResult(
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

    static Map<String, Object> recordDecline(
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

    static void insertLedger(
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
}
