-- 模型证据只追加。人工意见、任务进度和模型结论分表存储。
CREATE TABLE app_user (
    username VARCHAR(40) PRIMARY KEY,
    password_hash VARCHAR(90) NOT NULL,
    role_name VARCHAR(16) NOT NULL,
    enabled BOOLEAN NOT NULL,
    CHECK (role_name IN ('ADMIN','OPERATOR','REVIEWER','TECHNICIAN','VIEWER'))
);

CREATE TABLE farm (
    farm_id VARCHAR(40) PRIMARY KEY,
    display_name VARCHAR(100) NOT NULL
);

CREATE TABLE turbine (
    farm_id VARCHAR(40) NOT NULL,
    asset_id VARCHAR(40) NOT NULL,
    display_name VARCHAR(100) NOT NULL,
    location_note VARCHAR(255) NOT NULL,
    version INT NOT NULL,
    PRIMARY KEY (farm_id,asset_id),
    FOREIGN KEY (farm_id) REFERENCES farm(farm_id)
);

CREATE TABLE logged_event (
    event_id BIGINT PRIMARY KEY,
    farm_id VARCHAR(40) NOT NULL,
    asset_id VARCHAR(40) NOT NULL,
    window_start VARCHAR(40) NOT NULL,
    window_end VARCHAR(40) NOT NULL,
    fusion VARCHAR(20) NOT NULL,
    conflict_flag BOOLEAN NOT NULL,
    has_warning BOOLEAN NOT NULL,
    gap_count INT NOT NULL,
    revision CHAR(64) NOT NULL,
    snapshot MEDIUMTEXT NOT NULL,
    imported_at VARCHAR(32) NOT NULL,
    FOREIGN KEY (farm_id,asset_id) REFERENCES turbine(farm_id,asset_id),
    CHECK (fusion IN ('normal','review_required','anomaly'))
);
CREATE INDEX ix_event_fusion ON logged_event(fusion,event_id);

CREATE TABLE analysis_report (
    run_id VARCHAR(64) PRIMARY KEY,
    event_id BIGINT NOT NULL,
    requester VARCHAR(40) NOT NULL,
    created_at VARCHAR(32) NOT NULL,
    report_json MEDIUMTEXT NOT NULL,
    FOREIGN KEY (event_id) REFERENCES logged_event(event_id),
    FOREIGN KEY (requester) REFERENCES app_user(username)
);
CREATE INDEX ix_report_event ON analysis_report(event_id,created_at);

-- 请求与正式工单共用生命周期。独立审批通过前 work_no 必须为空。
CREATE TABLE maintenance_case (
    case_id VARCHAR(36) PRIMARY KEY,
    event_id BIGINT NOT NULL,
    active_event BIGINT UNIQUE,
    work_no VARCHAR(48) UNIQUE,
    priority VARCHAR(12) NOT NULL,
    state VARCHAR(24) NOT NULL,
    reason VARCHAR(1000) NOT NULL,
    requester VARCHAR(40) NOT NULL,
    reviewer VARCHAR(40),
    assignee VARCHAR(40),
    resolution VARCHAR(1000),
    created_at VARCHAR(32) NOT NULL,
    updated_at VARCHAR(32) NOT NULL,
    version INT NOT NULL,
    FOREIGN KEY (event_id) REFERENCES logged_event(event_id),
    FOREIGN KEY (requester) REFERENCES app_user(username),
    FOREIGN KEY (reviewer) REFERENCES app_user(username),
    FOREIGN KEY (assignee) REFERENCES app_user(username),
    CHECK (state IN ('PENDING','REJECTED','APPROVED','ASSIGNED','IN_PROGRESS','COMPLETED','CLOSED','WITHDRAWN')),
    CHECK ((state IN ('REJECTED','CLOSED','WITHDRAWN') AND active_event IS NULL)
        OR (state NOT IN ('REJECTED','CLOSED','WITHDRAWN') AND active_event IS NOT NULL AND active_event=event_id)),
    CHECK ((state IN ('PENDING','REJECTED','WITHDRAWN') AND work_no IS NULL)
        OR (state IN ('APPROVED','ASSIGNED','IN_PROGRESS','COMPLETED','CLOSED') AND work_no IS NOT NULL)),
    CHECK (reviewer IS NULL OR reviewer <> requester)
);
CREATE INDEX ix_case_event ON maintenance_case(event_id,created_at);
CREATE INDEX ix_case_state ON maintenance_case(state,updated_at);

CREATE TABLE event_review (
    review_id VARCHAR(36) PRIMARY KEY,
    event_id BIGINT NOT NULL,
    reviewer VARCHAR(40) NOT NULL,
    decision VARCHAR(24) NOT NULL,
    note VARCHAR(1000) NOT NULL,
    created_at VARCHAR(32) NOT NULL,
    FOREIGN KEY (event_id) REFERENCES logged_event(event_id),
    FOREIGN KEY (reviewer) REFERENCES app_user(username),
    CHECK (decision IN ('OBSERVE','INSPECT','MORE_DATA'))
);
CREATE INDEX ix_review_event ON event_review(event_id,created_at);

CREATE TABLE audit_entry (
    entry_id BIGINT AUTO_INCREMENT PRIMARY KEY,
    created_at VARCHAR(32) NOT NULL,
    actor VARCHAR(40) NOT NULL,
    action_name VARCHAR(48) NOT NULL,
    event_id BIGINT,
    target VARCHAR(96) NOT NULL,
    note VARCHAR(1100) NOT NULL
);
CREATE INDEX ix_audit_event ON audit_entry(event_id,entry_id);

-- 请求去重与状态变更在同一事务内提交，重复请求只取第一次操作的回执。
CREATE TABLE operation_receipt (
    actor VARCHAR(40) NOT NULL,
    request_id VARCHAR(36) NOT NULL,
    fingerprint CHAR(64) NOT NULL,
    response_json TEXT NOT NULL,
    PRIMARY KEY (actor, request_id)
);
