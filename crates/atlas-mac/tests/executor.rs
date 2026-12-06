use atlas_mac::*;
use atlas_mac::{MediaAction, MediaPayload};
use std::time::Duration;

const WALL: u64 = 1_700_000_000_000;

fn id(value: &str) -> OpaqueId {
    OpaqueId::new(value).unwrap()
}
fn generation(value: u64) -> Generation {
    Generation::new(value).unwrap()
}
fn at(millis: u64) -> Clock {
    wall_at(WALL + millis, millis)
}
fn wall_at(wall: u64, millis: u64) -> Clock {
    Clock::new(wall, Duration::from_millis(millis)).unwrap()
}

fn status(gen: u64, suspended: bool) -> Status {
    Status {
        protocol_version: ProtocolVersion,
        device_id: id("device"),
        instance_id: Some(id("instance")),
        generation: generation(gen),
        suspended,
        online: true,
        active_invocation_id: None,
    }
}

fn invocation() -> Invocation {
    Invocation {
        protocol_version: ProtocolVersion,
        invocation_id: id("invocation"),
        request_id: id("request"),
        session_id: id("session"),
        task_id: id("task"),
        device_id: id("device"),
        instance_id: id("instance"),
        generation: generation(2),
        tool_id: ToolId::Echo,
        arguments: ToolArguments::Echo(EchoPayload::new("hello").unwrap()),
        expires_at_unix_ms: UnixMillis::new(WALL + 15_000).unwrap(),
    }
}

fn registered() -> Executor {
    let mut executor = Executor::new(
        id("device"),
        id("instance"),
        Roots::new(vec![std::env::temp_dir()]),
    );
    let attempt = executor.prepare_registration(at(0)).unwrap();
    executor
        .acknowledge_registration(attempt, &status(1, true), at(0))
        .unwrap();
    executor
}

fn ready() -> Executor {
    let mut executor = registered();
    let attempt = executor.prepare_resume(at(1)).unwrap();
    assert_eq!(attempt.request().action, ControlAction::Resume);
    assert_eq!(attempt.request().expected_generation, generation(1));
    executor
        .acknowledge_resume(attempt, &status(2, false), at(2))
        .unwrap();
    executor
}

#[test]
fn starts_suspended_and_only_manual_acknowledgement_enables_echo() {
    let mut executor = Executor::new(
        id("device"),
        id("instance"),
        Roots::new(vec![std::env::temp_dir()]),
    );
    assert!(executor.is_suspended());
    assert_eq!(executor.execute(&invocation(), at(0)), Err(Error::Offline));
    assert!(executor.prepare_resume(at(0)).is_err());
    let attempt = executor.prepare_registration(at(0)).unwrap();
    executor
        .acknowledge_registration(attempt, &status(1, true), at(0))
        .unwrap();
    assert_eq!(
        executor.execute(&invocation(), at(1)),
        Err(Error::Suspended)
    );
    executor.observe_status(&status(2, false), at(2)).unwrap();
    assert!(executor.is_suspended());
    executor
        .acknowledge_heartbeat(&status(2, false), at(3), at(4))
        .unwrap();
    assert!(executor.is_suspended());
    let attempt = executor.prepare_resume(at(5)).unwrap();
    executor
        .acknowledge_resume(attempt, &status(3, false), at(6))
        .unwrap();
    let mut task = invocation();
    task.generation = generation(3);
    let result = executor.execute(&task, at(7)).unwrap();
    assert_eq!(result.output.text_value().unwrap(), "hello");
}

#[test]
fn registration_must_be_suspended_and_cannot_be_reused() {
    let mut executor = Executor::new(
        id("device"),
        id("instance"),
        Roots::new(vec![std::env::temp_dir()]),
    );
    let attempt = executor.prepare_registration(at(0)).unwrap();
    assert_eq!(
        executor.acknowledge_registration(attempt, &status(1, false), at(0)),
        Err(Error::InvalidState)
    );
    assert!(executor.is_suspended());
    let mut executor = registered();
    assert_eq!(
        executor.prepare_registration(at(14_000)).err(),
        Some(Error::AlreadyRegistered)
    );
    assert_eq!(
        executor.prepare_resume(at(15_000)).err(),
        Some(Error::LeaseExpired)
    );
}

#[test]
fn every_identity_and_generation_is_checked_before_execution() {
    for field in ["device", "instance", "generation"] {
        let mut executor = ready();
        let mut task = invocation();
        let error = match field {
            "device" => {
                task.device_id = id("other");
                Error::IdentityMismatch
            }
            "instance" => {
                task.instance_id = id("other");
                Error::IdentityMismatch
            }
            _ => {
                task.generation = generation(3);
                Error::GenerationMismatch
            }
        };
        assert_eq!(executor.execute(&task, at(10)), Err(error));
        assert_eq!(executor.completed_count(), 0);
    }
}

#[test]
fn wrong_status_identity_regression_and_semantics_fail_closed() {
    for field in ["device", "instance", "generation", "semantic"] {
        let mut executor = ready();
        let mut wrong = status(2, false);
        let error = match field {
            "device" => {
                wrong.device_id = id("other");
                Error::IdentityMismatch
            }
            "instance" => {
                wrong.instance_id = Some(id("other"));
                Error::IdentityMismatch
            }
            "generation" => {
                wrong.generation = generation(1);
                Error::GenerationMismatch
            }
            _ => {
                wrong.online = false;
                Error::InvalidState
            }
        };
        assert_eq!(executor.observe_status(&wrong, at(10)), Err(error));
        assert!(executor.is_suspended());
        assert!(executor.execute(&invocation(), at(11)).is_err());
        assert_eq!(executor.generation(), Some(generation(2)));
    }
}

#[test]
fn registration_rejects_mismatched_identity() {
    let mut executor = Executor::new(
        id("device"),
        id("instance"),
        Roots::new(vec![std::env::temp_dir()]),
    );
    let mut wrong = status(1, true);
    wrong.device_id = id("other");
    let attempt = executor.prepare_registration(at(0)).unwrap();
    assert_eq!(
        executor.acknowledge_registration(attempt, &wrong, at(0)),
        Err(Error::IdentityMismatch)
    );
    assert!(executor.is_suspended());
    assert_eq!(executor.generation(), None);
}

#[test]
fn identical_delivery_returns_exact_cached_result_without_reexecution() {
    let mut executor = ready();
    let task = invocation();
    let first = executor.execute(&task, at(10)).unwrap();
    for time in 11..100 {
        assert_eq!(executor.execute(&task, at(time)).unwrap(), first);
        assert_eq!(executor.completed_count(), 1);
    }
    assert_eq!(first.output.text_value().unwrap(), "hello");
    assert_eq!(first.instance_id, task.instance_id);
    assert_eq!(first.generation, task.generation);
    assert_eq!(first.invocation_id, task.invocation_id);
}

#[test]
fn same_id_with_any_changed_payload_is_rejected_without_losing_result() {
    for field in ["text", "request", "session", "task", "expiration"] {
        let mut executor = ready();
        let original = invocation();
        let result = executor.execute(&original, at(10)).unwrap();
        let mut changed = original.clone();
        match field {
            "text" => changed.arguments = ToolArguments::Echo(EchoPayload::new("mutated").unwrap()),
            "request" => changed.request_id = id("other"),
            "session" => changed.session_id = id("other"),
            "task" => changed.task_id = id("other"),
            _ => changed.expires_at_unix_ms = UnixMillis::new(WALL + 14_000).unwrap(),
        }
        assert_eq!(
            executor.execute(&changed, at(11)),
            Err(Error::InvocationConflict)
        );
        assert_eq!(executor.execute(&original, at(12)).unwrap(), result);
        assert_eq!(executor.completed_count(), 1);
    }
}

#[test]
fn results_are_retained_for_the_instance_lifetime_not_just_latest_task() {
    let mut executor = ready();
    let first_task = invocation();
    let first_result = executor.execute(&first_task, at(10)).unwrap();
    for number in 0..50 {
        let mut task = invocation();
        task.invocation_id = id(&format!("invocation_{number}"));
        executor.execute(&task, at(11 + number)).unwrap();
    }
    assert_eq!(
        executor.execute(&first_task, at(100)).unwrap(),
        first_result
    );
    assert_eq!(executor.completed_count(), 51);
    executor.local_abort();
    assert_eq!(executor.completed_count(), 51);
}

#[test]
fn local_abort_invalidates_pending_resume_and_ignores_unsuspended_updates() {
    let mut executor = registered();
    let old_attempt = executor.prepare_resume(at(1)).unwrap();
    executor.local_abort();
    assert_eq!(
        executor.acknowledge_resume(old_attempt, &status(2, false), at(2)),
        Err(Error::StaleAcknowledgement)
    );
    executor.observe_status(&status(2, false), at(3)).unwrap();
    executor
        .acknowledge_heartbeat(&status(2, false), at(4), at(5))
        .unwrap();
    assert!(executor.is_suspended());
    assert_eq!(
        executor.execute(&invocation(), at(6)),
        Err(Error::Suspended)
    );
}

#[test]
fn aborted_resume_generation_cannot_be_rearmed_for_an_old_ack() {
    let mut executor = registered();
    let pending = executor.prepare_resume(at(1)).unwrap();
    executor.local_abort();
    assert_eq!(
        executor.prepare_resume(at(2)).err(),
        Some(Error::StaleAcknowledgement)
    );
    assert_eq!(
        executor.acknowledge_resume(pending, &status(2, false), at(3)),
        Err(Error::StaleAcknowledgement)
    );
    executor.observe_status(&status(3, true), at(4)).unwrap();
    let fresh = executor.prepare_resume(at(5)).unwrap();
    executor
        .acknowledge_resume(fresh, &status(4, false), at(6))
        .unwrap();
    assert!(!executor.is_suspended());
}

#[test]
fn later_manual_attempt_invalidates_earlier_attempt() {
    let mut executor = registered();
    let first = executor.prepare_resume(at(1)).unwrap();
    let second = executor.prepare_resume(at(2)).unwrap();
    assert_eq!(
        executor.acknowledge_resume(first, &status(2, false), at(3)),
        Err(Error::StaleAcknowledgement)
    );
    executor
        .acknowledge_resume(second, &status(2, false), at(4))
        .unwrap();
    assert!(!executor.is_suspended());
}

#[test]
fn manual_resume_ack_requires_identity_exact_next_generation_and_online_state() {
    for field in [
        "device",
        "instance",
        "generation",
        "unchanged",
        "suspended",
        "offline",
    ] {
        let mut executor = registered();
        let attempt = executor.prepare_resume(at(1)).unwrap();
        let mut response = status(2, false);
        match field {
            "device" => response.device_id = id("other"),
            "instance" => response.instance_id = Some(id("other")),
            "generation" => response.generation = generation(3),
            "unchanged" => response.generation = generation(1),
            "suspended" => response.suspended = true,
            _ => {
                response.online = false;
                response.suspended = true;
            }
        }
        assert!(executor
            .acknowledge_resume(attempt, &response, at(2))
            .is_err());
        assert!(executor.is_suspended());
    }
}

#[test]
fn abort_resume_cannot_recover_old_or_previously_unseen_work() {
    let mut executor = ready();
    let old_task = invocation();
    executor.execute(&old_task, at(10)).unwrap();
    executor.local_abort();
    assert_eq!(executor.execute(&old_task, at(11)), Err(Error::Suspended));
    executor.observe_status(&status(3, true), at(12)).unwrap();
    let attempt = executor.prepare_resume(at(13)).unwrap();
    executor
        .acknowledge_resume(attempt, &status(4, false), at(14))
        .unwrap();
    assert_eq!(
        executor.execute(&old_task, at(15)),
        Err(Error::GenerationMismatch)
    );
    let mut unseen = old_task.clone();
    unseen.invocation_id = id("unseen");
    assert_eq!(
        executor.execute(&unseen, at(16)),
        Err(Error::GenerationMismatch)
    );
    let mut reused_id = old_task;
    reused_id.generation = generation(4);
    assert_eq!(
        executor.execute(&reused_id, at(17)),
        Err(Error::InvocationConflict)
    );
    assert_eq!(executor.completed_count(), 1);
}

#[test]
fn changed_generation_suspends_even_if_server_claims_running() {
    let mut executor = ready();
    executor.observe_status(&status(3, false), at(10)).unwrap();
    assert!(executor.is_suspended());
    assert_eq!(executor.generation(), Some(generation(3)));
    assert_eq!(
        executor.execute(&invocation(), at(11)),
        Err(Error::Suspended)
    );
}

#[test]
fn heartbeat_renews_only_a_live_lease_and_never_implicitly_resumes() {
    let mut executor = ready();
    executor
        .acknowledge_heartbeat(&status(2, false), at(14_000), at(14_100))
        .unwrap();
    let mut task = invocation();
    task.expires_at_unix_ms = UnixMillis::new(WALL + 30_000).unwrap();
    assert!(executor.execute(&task, at(20_000)).is_ok());
    executor.local_abort();
    executor
        .acknowledge_heartbeat(&status(2, false), at(21_000), at(21_100))
        .unwrap();
    assert!(executor.is_suspended());
    assert_eq!(executor.execute(&task, at(22_000)), Err(Error::Suspended));
}

#[test]
fn delayed_heartbeat_ack_is_bounded_from_send_not_receive() {
    let mut executor = ready();
    executor
        .acknowledge_heartbeat(&status(2, false), at(10_000), at(14_999))
        .unwrap();
    let mut task = invocation();
    task.expires_at_unix_ms = UnixMillis::new(WALL + 60_000).unwrap();
    assert!(executor.execute(&task, at(24_999)).is_ok());
    assert_eq!(
        executor.execute(&task, at(25_000)),
        Err(Error::LeaseExpired)
    );
}

#[test]
fn duplicate_heartbeat_and_status_cannot_extend_lease() {
    let mut executor = ready();
    executor
        .acknowledge_heartbeat(&status(2, false), at(10_000), at(10_001))
        .unwrap();
    executor
        .acknowledge_heartbeat(&status(2, false), at(10_000), at(24_000))
        .unwrap();
    executor
        .observe_status(&status(2, false), at(24_999))
        .unwrap();
    assert_eq!(
        executor.execute(&invocation(), at(25_000)),
        Err(Error::LeaseExpired)
    );
}

#[test]
fn stale_heartbeat_does_not_renew_or_regress_generation() {
    let mut executor = ready();
    executor
        .acknowledge_heartbeat(&status(2, false), at(10_000), at(10_001))
        .unwrap();
    assert_eq!(
        executor.acknowledge_heartbeat(&status(2, false), at(9_000), at(24_000)),
        Err(Error::StaleAcknowledgement)
    );
    assert_eq!(
        executor.execute(&invocation(), at(25_000)),
        Err(Error::LeaseExpired)
    );
}

#[test]
fn expiration_permanently_retires_instance_even_with_new_online_ack() {
    let mut executor = ready();
    assert_eq!(
        executor.execute(&invocation(), at(15_000)),
        Err(Error::LeaseExpired)
    );
    assert_eq!(
        executor.acknowledge_heartbeat(&status(2, false), at(15_001), at(15_002)),
        Err(Error::LeaseExpired)
    );
    assert_eq!(
        executor.prepare_resume(at(15_003)).err(),
        Some(Error::LeaseExpired)
    );
    assert_eq!(
        executor.prepare_registration(at(15_004)).err(),
        Some(Error::AlreadyRegistered)
    );
    assert!(executor.is_suspended());
}

#[test]
fn late_registration_ack_is_not_a_fresh_lease() {
    let mut executor = Executor::new(
        id("device"),
        id("instance"),
        Roots::new(vec![std::env::temp_dir()]),
    );
    let attempt = executor.prepare_registration(at(0)).unwrap();
    assert_eq!(
        executor.acknowledge_registration(attempt, &status(1, true), at(15_000)),
        Err(Error::LeaseExpired)
    );
    assert_eq!(
        executor.prepare_registration(at(15_001)).err(),
        Some(Error::LeaseExpired)
    );
}

#[test]
fn lost_registration_ack_retry_cannot_extend_the_initial_lease() {
    let mut executor = Executor::new(
        id("device"),
        id("instance"),
        Roots::new(vec![std::env::temp_dir()]),
    );
    // First register sent at t=0; its ACK is lost, so the caller retries at t=10.
    // The relay anchored the lease at the first registration (t=0 -> 15) and never
    // renews a still-live ID, so the retry must not extend the local lease past 15.
    executor.prepare_registration(at(0)).unwrap();
    let retry = executor.prepare_registration(at(10_000)).unwrap();
    executor
        .acknowledge_registration(retry, &status(1, true), at(10_001))
        .unwrap();
    let attempt = executor.prepare_resume(at(14_000)).unwrap();
    executor
        .acknowledge_resume(attempt, &status(2, false), at(14_001))
        .unwrap();
    let mut task = invocation();
    task.expires_at_unix_ms = UnixMillis::new(WALL + 29_000).unwrap();
    assert!(executor.execute(&task, at(14_002)).is_ok());
    assert_eq!(
        executor.execute(&task, at(16_000)),
        Err(Error::LeaseExpired)
    );
}

#[test]
fn invocation_expiration_is_checked_on_first_and_duplicate_delivery() {
    let mut executor = ready();
    let mut task = invocation();
    task.expires_at_unix_ms = UnixMillis::new(WALL + 20).unwrap();
    assert!(executor.execute(&task, at(19)).is_ok());
    assert_eq!(
        executor.execute(&task, at(20)),
        Err(Error::InvocationExpired)
    );
    task.invocation_id = id("unseen");
    assert_eq!(
        executor.execute(&task, at(21)),
        Err(Error::InvocationExpired)
    );
    assert_eq!(executor.completed_count(), 1);
}

#[test]
fn duplicate_delivery_never_extends_monotonic_invocation_deadline() {
    let mut executor = ready();
    let mut task = invocation();
    task.expires_at_unix_ms = UnixMillis::new(WALL + 60_000).unwrap();
    let result = executor.execute(&task, at(1_000)).unwrap();
    executor
        .acknowledge_heartbeat(&status(2, false), at(14_000), at(14_001))
        .unwrap();
    assert_eq!(executor.execute(&task, at(15_999)).unwrap(), result);
    assert_eq!(
        executor.execute(&task, wall_at(WALL - 60_000, 16_000)),
        Err(Error::InvocationExpired)
    );
    assert_eq!(executor.completed_count(), 1);
}

#[test]
fn wall_clock_rollback_cannot_extend_lease_or_revive_expired_invocation() {
    let mut executor = ready();
    let mut task = invocation();
    task.expires_at_unix_ms = UnixMillis::new(WALL + 100).unwrap();
    assert_eq!(
        executor.execute(&task, at(100)),
        Err(Error::InvocationExpired)
    );
    assert_eq!(
        executor.execute(&task, wall_at(WALL, 101)),
        Err(Error::InvocationExpired)
    );
    let task = invocation();
    assert_eq!(
        executor.execute(&task, wall_at(WALL - 60_000, 15_000)),
        Err(Error::LeaseExpired)
    );
}

#[test]
fn wall_clock_forward_jump_is_sticky_even_at_same_monotonic_time() {
    let mut executor = ready();
    let mut task = invocation();
    task.expires_at_unix_ms = UnixMillis::new(WALL + 1_000).unwrap();
    assert_eq!(
        executor.execute(&task, wall_at(WALL + 2_000, 10)),
        Err(Error::InvocationExpired)
    );
    assert_eq!(
        executor.execute(&task, wall_at(WALL, 10)),
        Err(Error::InvocationExpired)
    );
    assert_eq!(
        executor.execute(&invocation(), wall_at(WALL + 15_000, 11)),
        Err(Error::LeaseExpired)
    );
}

#[test]
fn request_clock_high_water_survives_rollback_before_ack() {
    let mut executor = ready();
    executor
        .acknowledge_heartbeat(
            &status(2, false),
            wall_at(WALL + 2_000, 10),
            wall_at(WALL, 11),
        )
        .unwrap();
    let mut task = invocation();
    task.expires_at_unix_ms = UnixMillis::new(WALL + 1_000).unwrap();
    assert_eq!(
        executor.execute(&task, wall_at(WALL, 12)),
        Err(Error::InvocationExpired)
    );
}

#[test]
fn submillisecond_ticks_do_not_discard_monotonic_time() {
    let mut executor = ready();
    let mut task = invocation();
    task.expires_at_unix_ms = UnixMillis::new(WALL + 3).unwrap();
    for micros in [2_100, 2_200, 2_500, 2_900] {
        let now = Clock::new(WALL, Duration::from_micros(micros)).unwrap();
        assert!(executor.execute(&task, now).is_ok());
    }
    assert_eq!(
        executor.execute(&task, wall_at(WALL, 3)),
        Err(Error::InvocationExpired)
    );
}

#[test]
fn backwards_monotonic_clock_is_fail_closed_and_permanent() {
    let mut executor = ready();
    assert!(executor.execute(&invocation(), at(10)).is_ok());
    assert_eq!(
        executor.execute(&invocation(), at(9)),
        Err(Error::InvalidClock)
    );
    assert!(executor.is_suspended());
    assert_eq!(
        executor.execute(&invocation(), at(11)),
        Err(Error::LeaseExpired)
    );
}

#[test]
fn invalid_clock_and_integer_overflow_cannot_grant_a_lease() {
    let mut executor = ready();
    assert_eq!(
        executor.acknowledge_heartbeat(&status(2, false), at(11), at(10)),
        Err(Error::InvalidClock)
    );
    assert!(executor.is_suspended());
    let mut executor = Executor::new(
        id("device"),
        id("instance"),
        Roots::new(vec![std::env::temp_dir()]),
    );
    let now = wall_at(MAX_WIRE_INTEGER, 0);
    let attempt = executor.prepare_registration(now).unwrap();
    assert_eq!(
        executor.acknowledge_registration(attempt, &status(1, true), now),
        Err(Error::InvalidExpiration)
    );
    assert!(executor.is_suspended());
    let mut executor = Executor::new(
        id("device"),
        id("instance"),
        Roots::new(vec![std::env::temp_dir()]),
    );
    let now = Clock::new(WALL, Duration::MAX).unwrap();
    let attempt = executor.prepare_registration(now).unwrap();
    assert_eq!(
        executor.acknowledge_registration(attempt, &status(1, true), now),
        Err(Error::InvalidClock)
    );
    let mut executor = Executor::new(
        id("device"),
        id("instance"),
        Roots::new(vec![std::env::temp_dir()]),
    );
    let attempt = executor.prepare_registration(at(0)).unwrap();
    executor
        .acknowledge_registration(attempt, &status(MAX_WIRE_INTEGER, true), at(0))
        .unwrap();
    assert_eq!(
        executor.prepare_resume(at(1)).err(),
        Some(Error::InvalidGeneration)
    );
}

#[test]
fn connection_failure_suspends_independently_and_heartbeat_is_not_resume() {
    let mut executor = ready();
    executor.connection_failed();
    assert!(executor.is_suspended());
    assert_eq!(executor.execute(&invocation(), at(10)), Err(Error::Offline));
    assert_eq!(executor.prepare_resume(at(11)).err(), Some(Error::Offline));
    executor
        .acknowledge_heartbeat(&status(2, false), at(12), at(13))
        .unwrap();
    assert_eq!(
        executor.execute(&invocation(), at(14)),
        Err(Error::Suspended)
    );
}

#[test]
fn offline_status_retires_instance_and_relay_restart_is_rejected() {
    let mut executor = ready();
    let mut offline = status(3, true);
    offline.online = false;
    assert_eq!(
        executor.observe_status(&offline, at(10)),
        Err(Error::LeaseExpired)
    );
    assert!(executor.is_suspended());
    assert_eq!(
        executor.observe_status(&status(4, false), at(11)),
        Err(Error::LeaseExpired)
    );
    let mut executor = ready();
    offline.instance_id = None;
    assert_eq!(
        executor.observe_status(&offline, at(10)),
        Err(Error::IdentityMismatch)
    );
    assert!(executor.is_suspended());
}

#[test]
fn dispatcher_routes_read_tools_and_rejects_mismatches() {
    let dir = std::env::temp_dir().join(format!(
        "atlas-mac-exec-{}-{}",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos()
    ));
    std::fs::create_dir_all(&dir).unwrap();
    std::fs::write(dir.join("greet.txt"), "hola mundo").unwrap();

    let mut executor = Executor::new(id("device"), id("instance"), Roots::new(vec![dir.clone()]));
    let attempt = executor.prepare_registration(at(0)).unwrap();
    executor
        .acknowledge_registration(attempt, &status(1, true), at(0))
        .unwrap();
    let attempt = executor.prepare_resume(at(1)).unwrap();
    executor
        .acknowledge_resume(attempt, &status(2, false), at(2))
        .unwrap();

    let mut read = invocation();
    read.invocation_id = id("read");
    read.tool_id = ToolId::ReadFile;
    read.arguments = ToolArguments::Path(PathPayload {
        path: ToolPath::new(dir.join("greet.txt").to_str().unwrap()).unwrap(),
    });
    let result = executor.execute(&read, at(3)).unwrap();
    assert_eq!(result.output.text_value().unwrap(), "hola mundo");

    let mut list = invocation();
    list.invocation_id = id("list");
    list.tool_id = ToolId::ListDir;
    list.arguments = ToolArguments::Path(PathPayload {
        path: ToolPath::new(dir.to_str().unwrap()).unwrap(),
    });
    let result = executor.execute(&list, at(4)).unwrap();
    assert!(result.output.text_value().unwrap().contains("greet.txt"));

    let mut mismatch = invocation();
    mismatch.invocation_id = id("mismatch");
    mismatch.arguments = ToolArguments::Path(PathPayload {
        path: ToolPath::new(dir.to_str().unwrap()).unwrap(),
    });
    assert_eq!(
        executor.execute(&mismatch, at(5)),
        Err(Error::InvalidArguments)
    );

    std::fs::remove_dir_all(&dir).unwrap();
}

#[test]
fn dispatcher_ejecuta_escritura_renombrado_e_info() {
    let dir = std::env::temp_dir().join(format!(
        "atlas-dispatch-{}-{}",
        std::process::id(),
        std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .unwrap()
            .as_nanos()
    ));
    std::fs::create_dir_all(&dir).unwrap();
    let mut executor = Executor::new(id("device"), id("instance"), Roots::new(vec![dir.clone()]));
    let attempt = executor.prepare_registration(at(0)).unwrap();
    executor
        .acknowledge_registration(attempt, &status(1, true), at(0))
        .unwrap();
    let attempt = executor.prepare_resume(at(1)).unwrap();
    executor
        .acknowledge_resume(attempt, &status(2, false), at(2))
        .unwrap();

    let target = dir.join("n.txt");
    let mut task = invocation();
    task.generation = generation(2);
    task.tool_id = ToolId::WriteFile;
    task.arguments = ToolArguments::Write(WritePayload {
        path: ToolPath::new(target.to_str().unwrap()).unwrap(),
        content: FileText::new("hola").unwrap(),
        expected_hash: None,
    });
    let result = executor.execute(&task, at(3)).unwrap();
    assert!(result.output.text_value().unwrap().starts_with("Escrito «"));
    assert_eq!(std::fs::read_to_string(&target).unwrap(), "hola");

    let renamed = dir.join("m.txt");
    let mut task = invocation();
    task.generation = generation(2);
    task.invocation_id = id("invocation-2");
    task.tool_id = ToolId::Rename;
    task.arguments = ToolArguments::Rename(RenamePayload {
        from: ToolPath::new(target.to_str().unwrap()).unwrap(),
        to: ToolPath::new(renamed.to_str().unwrap()).unwrap(),
    });
    let result = executor.execute(&task, at(4)).unwrap();
    assert!(result.output.text_value().unwrap().starts_with("Movido «"));
    assert!(renamed.exists());

    let mut task = invocation();
    task.generation = generation(2);
    task.invocation_id = id("invocation-3");
    task.tool_id = ToolId::FileInfo;
    task.arguments = ToolArguments::Path(PathPayload {
        path: ToolPath::new(renamed.to_str().unwrap()).unwrap(),
    });
    let result = executor.execute(&task, at(5)).unwrap();
    assert!(matches!(result.output, OutputPayload::Info(ref info) if info.exists));
    std::fs::remove_dir_all(&dir).unwrap();
}

#[test]
fn restart_uses_new_instance_and_never_accepts_old_delivery() {
    let mut executor = Executor::new(
        id("device"),
        id("new_instance"),
        Roots::new(vec![std::env::temp_dir()]),
    );
    let mut new_status = status(3, true);
    new_status.instance_id = Some(id("new_instance"));
    let attempt = executor.prepare_registration(at(0)).unwrap();
    executor
        .acknowledge_registration(attempt, &new_status, at(0))
        .unwrap();
    let attempt = executor.prepare_resume(at(1)).unwrap();
    new_status.generation = generation(4);
    new_status.suspended = false;
    executor
        .acknowledge_resume(attempt, &new_status, at(2))
        .unwrap();
    assert_eq!(
        executor.execute(&invocation(), at(3)),
        Err(Error::IdentityMismatch)
    );
    assert_eq!(executor.completed_count(), 0);
}

use std::sync::Arc;

struct FakeBridge;
impl atlas_mac::AppBridge for FakeBridge {
    fn running(&self) -> Vec<atlas_mac::AppRef> {
        vec![atlas_mac::AppRef {
            name: "Spotify".into(),
            bundle_id: "com.spotify.client".into(),
            url: "file:///Applications/Spotify.app".into(),
            aliases: Vec::new(),
        }]
    }
    fn installed(&self) -> Vec<atlas_mac::AppRef> {
        self.running()
    }
    fn open(&self, _: &atlas_mac::AppRef) -> std::result::Result<(), String> {
        Ok(())
    }
    fn terminate(
        &self,
        _: &atlas_mac::AppRef,
    ) -> std::result::Result<atlas_mac::CloseOutcome, String> {
        Ok(atlas_mac::CloseOutcome::Gone)
    }
}

fn apps_executor(bridge: Option<Arc<dyn atlas_mac::AppBridge>>) -> Executor {
    let mut executor = Executor::new(
        id("device"),
        id("instance"),
        Roots::new(vec![std::env::temp_dir()]),
    );
    if let Some(bridge) = bridge {
        executor = executor.with_app_bridge(bridge);
    }
    let attempt = executor.prepare_registration(at(0)).unwrap();
    executor
        .acknowledge_registration(attempt, &status(1, true), at(0))
        .unwrap();
    let attempt = executor.prepare_resume(at(1)).unwrap();
    executor
        .acknowledge_resume(attempt, &status(2, false), at(2))
        .unwrap();
    executor
}

fn apps_invocation(tool: ToolId, payload: AppsPayload, inv_id: &str) -> Invocation {
    let mut inv = invocation(); // generation(2), device/instance correctos
    inv.invocation_id = id(inv_id);
    inv.tool_id = tool;
    inv.arguments = ToolArguments::Apps(payload);
    inv
}

#[test]
fn apps_open_close_and_list_route_through_bridge() {
    let mut executor = apps_executor(Some(Arc::new(FakeBridge)));
    let open = executor
        .execute(
            &apps_invocation(
                ToolId::Apps,
                AppsPayload {
                    action: AppsAction::Open,
                    name: Some("Spotify".into()),
                    bundle_id: None,
                    query: None,
                },
                "a-open",
            ),
            at(3),
        )
        .unwrap();
    assert_eq!(open.output.text_value(), Some("Abierta «Spotify»"));

    let mut executor = apps_executor(Some(Arc::new(FakeBridge)));
    let close = executor
        .execute(
            &apps_invocation(
                ToolId::Apps,
                AppsPayload {
                    action: AppsAction::Close,
                    name: Some("Spotify".into()),
                    bundle_id: None,
                    query: None,
                },
                "a-close",
            ),
            at(3),
        )
        .unwrap();
    assert_eq!(close.output.text_value(), Some("Cerrada «Spotify»"));

    let mut executor = apps_executor(Some(Arc::new(FakeBridge)));
    let list = executor
        .execute(
            &apps_invocation(
                ToolId::Apps,
                AppsPayload {
                    action: AppsAction::List,
                    name: None,
                    bundle_id: None,
                    query: None,
                },
                "a-list",
            ),
            at(3),
        )
        .unwrap();
    match list.output {
        OutputPayload::Apps(out) => assert_eq!(out.apps[0].bundle_id, "com.spotify.client"),
        _ => panic!("esperaba OutputPayload::Apps"),
    }
}

#[test]
fn apps_sin_puente_devuelve_texto_no_disponible() {
    let mut executor = apps_executor(None);
    let out = executor
        .execute(
            &apps_invocation(
                ToolId::Apps,
                AppsPayload {
                    action: AppsAction::Open,
                    name: Some("Spotify".into()),
                    bundle_id: None,
                    query: None,
                },
                "a-none",
            ),
            at(3),
        )
        .unwrap();
    assert_eq!(
        out.output.text_value(),
        Some("Hefesto no puede gestionar apps")
    );
}

struct FakeKeyboard;
impl atlas_mac::KeyboardBridge for FakeKeyboard {
    fn can_post(&self, _: bool) -> bool {
        true
    }
    fn secure_input(&self) -> bool {
        false
    }
    fn frontmost_app(&self) -> Option<String> {
        Some("TextEdit".into())
    }
    fn type_text(&self, _: &str) -> std::result::Result<(), String> {
        Ok(())
    }
    fn press(&self, _: u8, _: u16) -> std::result::Result<(), String> {
        Ok(())
    }
    fn press_system(&self, _: u32, _: u8) -> std::result::Result<(), String> {
        Ok(())
    }
}

fn keyboard_executor() -> Executor {
    apps_executor(None).with_keyboard_bridge(Arc::new(FakeKeyboard))
}

fn keyboard_invocation(
    action: KeyboardAction,
    text: Option<&str>,
    combo: Option<&str>,
    inv_id: &str,
) -> Invocation {
    let mut inv = invocation();
    inv.invocation_id = id(inv_id);
    inv.tool_id = ToolId::Keyboard;
    inv.arguments = ToolArguments::Keyboard(KeyboardPayload {
        action,
        text: text.map(str::to_owned),
        combo: combo.map(str::to_owned),
    });
    inv
}

#[test]
fn keyboard_type_se_enruta_por_el_puente_inyectado() {
    let mut executor = keyboard_executor();
    let out = executor
        .execute(
            &keyboard_invocation(KeyboardAction::Type, Some("hola"), None, "k-type"),
            at(3),
        )
        .unwrap();
    assert_eq!(
        out.output.text_value(),
        Some("Escrito 4 caracteres en «TextEdit»")
    );
}

#[test]
fn keyboard_combo_se_enruta_por_el_puente_inyectado() {
    let mut executor = keyboard_executor();
    let out = executor
        .execute(
            &keyboard_invocation(KeyboardAction::Combo, None, Some("cmd+s"), "k-combo"),
            at(3),
        )
        .unwrap();
    assert_eq!(out.output.text_value(), Some("Pulsado cmd+s en «TextEdit»"));
}

#[test]
fn keyboard_sin_puente_devuelve_texto_no_disponible() {
    let mut executor = apps_executor(None);
    let out = executor
        .execute(
            &keyboard_invocation(KeyboardAction::Type, Some("hola"), None, "k-none"),
            at(3),
        )
        .unwrap();
    assert_eq!(out.output.text_value(), Some("Hefesto no puede teclear"));
}

fn media_invocation(action: MediaAction, count: Option<u8>, inv_id: &str) -> Invocation {
    let mut inv = invocation();
    inv.invocation_id = id(inv_id);
    inv.tool_id = ToolId::Media;
    inv.arguments = ToolArguments::Media(MediaPayload {
        action,
        count,
        level: None,
    });
    inv
}

#[test]
fn media_se_enruta_por_el_puente_de_teclado_inyectado() {
    let mut executor = keyboard_executor();
    let out = executor
        .execute(
            &media_invocation(MediaAction::VolumeUp, Some(2), "m-volume"),
            at(3),
        )
        .unwrap();
    assert_eq!(out.output.text_value(), Some("Subido 2 pasos de volumen"));
}

#[test]
fn media_sin_puente_devuelve_texto_no_disponible() {
    let mut executor = apps_executor(None);
    let out = executor
        .execute(&media_invocation(MediaAction::Mute, None, "m-none"), at(3))
        .unwrap();
    assert_eq!(
        out.output.text_value(),
        Some("Hefesto no puede controlar multimedia")
    );
}

struct FakeWindows;

fn two_windows() -> Vec<atlas_mac::windows::WindowInfo> {
    vec![
        atlas_mac::windows::WindowInfo {
            app: "TextEdit".into(),
            title: "Documento".into(),
            x: 0,
            y: 0,
            width: 800,
            height: 600,
            focused: true,
            minimized: false,
        },
        atlas_mac::windows::WindowInfo {
            app: "TextEdit".into(),
            title: "Notas".into(),
            x: 40,
            y: 50,
            width: 640,
            height: 480,
            focused: false,
            minimized: false,
        },
    ]
}

impl atlas_mac::windows::WindowBridge for FakeWindows {
    fn permission(&self) -> bool {
        true
    }
    fn list(
        &self,
        _: Option<&str>,
    ) -> std::result::Result<Vec<atlas_mac::windows::WindowInfo>, atlas_mac::windows::WindowFailure>
    {
        Ok(two_windows())
    }
    fn move_to(
        &self,
        _: &atlas_mac::windows::WindowTarget,
        x: i32,
        y: i32,
    ) -> std::result::Result<atlas_mac::windows::WindowInfo, atlas_mac::windows::WindowFailure>
    {
        let mut info = two_windows().remove(0);
        info.x = x;
        info.y = y;
        Ok(info)
    }
    fn place(
        &self,
        _: &atlas_mac::windows::WindowTarget,
        place: WindowPlace,
        screen: Option<WindowScreen>,
    ) -> std::result::Result<atlas_mac::windows::PlacedWindow, atlas_mac::windows::WindowFailure>
    {
        let mut info = two_windows().remove(0);
        match place {
            WindowPlace::Left => info.x = 0,
            WindowPlace::Right => {
                info.x = 960;
                info.width = 960;
            }
            WindowPlace::Center => info.x = 560,
            WindowPlace::Maximize => {
                info.x = 0;
                info.y = 25;
                info.width = 1920;
                info.height = 1030;
            }
        }
        Ok(atlas_mac::windows::PlacedWindow {
            info,
            screen: screen.map(|_| "Display".to_owned()),
        })
    }
    fn resize(
        &self,
        _: &atlas_mac::windows::WindowTarget,
        width: u32,
        height: u32,
    ) -> std::result::Result<atlas_mac::windows::WindowInfo, atlas_mac::windows::WindowFailure>
    {
        let mut info = two_windows().remove(0);
        info.width = width;
        info.height = height;
        Ok(info)
    }
    fn focus(
        &self,
        _: &atlas_mac::windows::WindowTarget,
    ) -> std::result::Result<atlas_mac::windows::WindowInfo, atlas_mac::windows::WindowFailure>
    {
        Ok(two_windows().remove(0))
    }
}

fn windows_payload(action: WindowAction) -> WindowsPayload {
    WindowsPayload {
        action,
        app: None,
        title: None,
        index: None,
        x: None,
        y: None,
        width: None,
        height: None,
        place: None,
        screen: None,
    }
}

fn windows_executor() -> Executor {
    apps_executor(None).with_window_bridge(Arc::new(FakeWindows))
}

fn windows_invocation(payload: WindowsPayload) -> Invocation {
    let mut inv = invocation();
    inv.invocation_id = id("w");
    inv.tool_id = ToolId::Windows;
    inv.arguments = ToolArguments::Windows(payload);
    inv
}

#[test]
fn windows_list_se_enruta_por_el_puente_inyectado() {
    let mut executor = windows_executor();
    let out = executor
        .execute(
            &windows_invocation(windows_payload(WindowAction::ListWindows)),
            at(3),
        )
        .unwrap();
    let OutputPayload::Windows(list) = out.output else {
        panic!("la lista debe producir OutputPayload::Windows");
    };
    assert_eq!(list.windows.len(), 2);
}

#[test]
fn windows_move_se_enruta_por_el_puente_inyectado() {
    let mut executor = windows_executor();
    let payload = WindowsPayload {
        app: Some("TextEdit".into()),
        x: Some(10),
        y: Some(20),
        ..windows_payload(WindowAction::MoveWindow)
    };
    let out = executor
        .execute(&windows_invocation(payload), at(3))
        .unwrap();
    assert_eq!(
        out.output.text_value(),
        Some("Ventana «Documento» de «TextEdit» movida a 10,20")
    );
}

#[test]
fn windows_move_place_se_enruta_por_el_puente_inyectado() {
    let mut executor = windows_executor();
    let payload = WindowsPayload {
        app: Some("TextEdit".into()),
        place: Some(WindowPlace::Right),
        ..windows_payload(WindowAction::MoveWindow)
    };
    let out = executor
        .execute(&windows_invocation(payload), at(3))
        .unwrap();
    assert_eq!(
        out.output.text_value(),
        Some("Ventana «Documento» de «TextEdit» a la derecha en 960,0 (960×600)")
    );
}

#[test]
fn windows_sin_puente_devuelve_texto_no_disponible() {
    let mut executor = apps_executor(None);
    let out = executor
        .execute(
            &windows_invocation(windows_payload(WindowAction::ListWindows)),
            at(3),
        )
        .unwrap();
    assert_eq!(
        out.output.text_value(),
        Some("Hefesto no puede gestionar ventanas")
    );
}

struct FakeSystem;

impl atlas_mac::system::SystemBridge for FakeSystem {
    fn run(
        &self,
        action: SystemAction,
    ) -> std::result::Result<String, atlas_mac::system::SystemFailure> {
        Ok(format!("salida {action:?}"))
    }
}

fn system_invocation(payload: SystemPayload) -> Invocation {
    let mut inv = invocation();
    inv.invocation_id = id("s");
    inv.tool_id = ToolId::System;
    inv.arguments = ToolArguments::System(payload);
    inv
}

#[test]
fn system_se_enruta_por_el_puente_inyectado() {
    let mut executor = apps_executor(None).with_system_bridge(Arc::new(FakeSystem));
    let out = executor
        .execute(
            &system_invocation(SystemPayload {
                action: SystemAction::Uptime,
            }),
            at(3),
        )
        .unwrap();
    assert_eq!(
        out.output.text_value(),
        Some("Tiempo encendido:\nsalida Uptime")
    );
}

#[test]
fn system_sin_puente_devuelve_texto_no_disponible() {
    let mut executor = apps_executor(None);
    let out = executor
        .execute(
            &system_invocation(SystemPayload {
                action: SystemAction::Disk,
            }),
            at(3),
        )
        .unwrap();
    assert_eq!(
        out.output.text_value(),
        Some("Hefesto no puede consultar el sistema")
    );
}

struct FakeTerminal;

impl atlas_mac::terminal::TerminalBridge for FakeTerminal {
    fn run(
        &self,
        program: &str,
        args: &[String],
    ) -> std::result::Result<
        atlas_mac::terminal::TerminalOutcome,
        atlas_mac::terminal::TerminalFailure,
    > {
        Ok(atlas_mac::terminal::TerminalOutcome {
            code: 0,
            stdout: format!("{program} {}", args.join(" ")),
            stderr: String::new(),
        })
    }
}

fn terminal_invocation(program: &str, args: &[&str]) -> Invocation {
    let mut inv = invocation();
    inv.invocation_id = id("t");
    inv.tool_id = ToolId::Terminal;
    inv.arguments = ToolArguments::Terminal(TerminalPayload {
        program: program.to_owned(),
        args: args.iter().map(|arg| (*arg).to_owned()).collect(),
    });
    inv
}

#[test]
fn terminal_se_enruta_por_el_puente_inyectado() {
    let mut executor = apps_executor(None).with_terminal_bridge(Arc::new(FakeTerminal));
    let out = executor
        .execute(&terminal_invocation("/bin/echo", &["hola"]), at(3))
        .unwrap();
    assert_eq!(
        out.output.text_value(),
        Some("Salida (código 0):\n/bin/echo hola")
    );
}

#[test]
fn terminal_sin_puente_devuelve_texto_no_disponible() {
    let mut executor = apps_executor(None);
    let out = executor
        .execute(&terminal_invocation("/bin/ls", &[]), at(3))
        .unwrap();
    assert_eq!(
        out.output.text_value(),
        Some("Hefesto no puede ejecutar comandos")
    );
}

struct FakeCapture;

impl atlas_mac::capture::CaptureBridge for FakeCapture {
    fn capture(
        &self,
        _target: CaptureTarget,
    ) -> std::result::Result<atlas_mac::capture::CaptureOutcome, atlas_mac::capture::CaptureFailure>
    {
        Ok(atlas_mac::capture::CaptureOutcome {
            file_name: "captura.png".to_owned(),
            text: "texto".to_owned(),
        })
    }
}

fn capture_invocation() -> Invocation {
    let mut inv = invocation();
    inv.invocation_id = id("c");
    inv.tool_id = ToolId::Capture;
    inv.arguments = ToolArguments::Capture(CapturePayload {
        target: CaptureTarget::Screen,
    });
    inv
}

#[test]
fn capture_se_enruta_por_el_puente_inyectado() {
    let mut executor = apps_executor(None).with_capture_bridge(Arc::new(FakeCapture));
    let out = executor.execute(&capture_invocation(), at(3)).unwrap();
    assert_eq!(
        out.output.text_value(),
        Some("Captura guardada: captura.png\nTexto reconocido:\ntexto")
    );
}

#[test]
fn capture_sin_puente_devuelve_texto_no_disponible() {
    let mut executor = apps_executor(None);
    let out = executor.execute(&capture_invocation(), at(3)).unwrap();
    assert_eq!(
        out.output.text_value(),
        Some("Hefesto no puede capturar la pantalla")
    );
}
