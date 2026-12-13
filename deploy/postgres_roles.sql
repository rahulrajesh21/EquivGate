-- EquivGate Postgres roles. Run as the database owner after the schema exists.
-- The app role can append evidence but never change or remove it; triggers enforce the
-- same rule for the owner as well (see control/db.py APPEND_ONLY_TABLES).

CREATE ROLE equivgate_app LOGIN;  -- set a password or use IAM auth

GRANT CONNECT ON DATABASE equivgate TO equivgate_app;
GRANT USAGE ON SCHEMA public TO equivgate_app;

-- Mutable operational state.
GRANT SELECT, INSERT, UPDATE ON runs, jobs, ledger_head TO equivgate_app;

-- Evidence: insert and read only.
GRANT SELECT, INSERT ON
    ledger_entries, certificates, release_approvals, replay_runs, compliance_rulings,
    virtual_write_ledger, run_transitions, candidates, swarm_messages, schema_meta
TO equivgate_app;

GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA public TO equivgate_app;
REVOKE UPDATE, DELETE, TRUNCATE ON
    ledger_entries, certificates, release_approvals, replay_runs, compliance_rulings,
    virtual_write_ledger, run_transitions, candidates, swarm_messages
FROM equivgate_app;
