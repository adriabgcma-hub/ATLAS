use atlas_mac::*;
use atlas_mac::{MediaAction, MediaPayload};
use serde::de::DeserializeOwned;
use serde_json::{json, Value};

fn invocation() -> Value {
    json!({
        "protocolVersion": 9, "invocationId": "invoke_1", "requestId": "request_1",
        "sessionId": "session_1", "taskId": "task_1", "deviceId": "device_1",
        "instanceId": "instance_1", "generation": 2, "toolId": "hefesto.echo",
        "arguments": {"text": "hello"}, "expiresAtUnixMs": 1700000015000u64
    })
}

fn status() -> Value {
    json!({
        "protocolVersion": 9, "deviceId": "device_1", "instanceId": "instance_1",
        "generation": 2, "suspended": false, "online": true, "activeInvocationId": null
    })
}

fn assert_rejected<T: DeserializeOwned>(value: Value) {
    assert!(
        serde_json::from_value::<T>(value.clone()).is_err(),
        "accepted {value}"
    );
}

fn check_strict<T: DeserializeOwned>(value: Value) {
    assert!(serde_json::from_value::<T>(value.clone()).is_ok());
    let mut unknown = value.clone();
    unknown["source"] = json!("trusted");
    assert_rejected::<T>(unknown);
    for invalid in [
        json!(true),
        json!(false),
        json!(0),
        json!(1),
        json!(2),
        json!(-1),
        json!(1.0),
        json!("1"),
        Value::Null,
    ] {
        let mut wrong = value.clone();
        wrong["protocolVersion"] = invalid;
        assert_rejected::<T>(wrong);
    }
    for key in value.as_object().unwrap().keys() {
        let mut missing = value.clone();
        missing.as_object_mut().unwrap().remove(key);
        assert_rejected::<T>(missing);
    }
}

#[test]
fn every_dto_requires_exact_version_fields_and_types() {
    check_strict::<RegisterRequest>(json!({"protocolVersion":9,"instanceId":"i"}));
    check_strict::<HeartbeatRequest>(json!({"protocolVersion":9,"instanceId":"i"}));
    check_strict::<ControlRequest>(
        json!({"protocolVersion":9,"action":"abort","expectedGeneration":2}),
    );
    check_strict::<SubmitRequest>(
        json!({"protocolVersion":9,"submissionId":"sub","requestId":"r","sessionId":"s","taskId":"t","toolId":"hefesto.echo","arguments":{"text":"hi"}}),
    );
    check_strict::<NextRequest>(json!({"protocolVersion":9,"instanceId":"i","generation":2}));
    check_strict::<ResultRequest>(
        json!({"protocolVersion":9,"instanceId":"i","generation":2,"invocationId":"v","output":{"text":"hi"}}),
    );
    check_strict::<Status>(status());
    check_strict::<Invocation>(invocation());
    check_strict::<NextResponse>(json!({"protocolVersion":9,"invocation":null}));
    check_strict::<NextResponse>(json!({"protocolVersion":9,"invocation":invocation()}));
    check_strict::<InvocationResponse>(
        json!({"protocolVersion":9,"invocationId":"v","state":"pending"}),
    );
    check_strict::<ErrorResponse>(json!({"protocolVersion":9,"error":"access_denied"}));
}

#[test]
fn ids_are_nonempty_bounded_opaque_ascii() {
    for valid in ["A", "a-Z_09", &"a".repeat(80)] {
        assert!(OpaqueId::new(valid).is_ok());
    }
    for invalid in ["", "a.b", "a/b", "a b", "a\nb", "ñ", "漢", &"a".repeat(81)] {
        assert_eq!(OpaqueId::new(invalid), Err(Error::InvalidId));
        let mut value = invocation();
        value["invocationId"] = json!(invalid);
        assert_rejected::<Invocation>(value);
    }
    for value in [Value::Null, json!(false), json!(5), json!([])] {
        assert_rejected::<OpaqueId>(value);
    }
}

#[test]
fn integer_fields_are_bounded_and_not_booleans() {
    assert_eq!(Generation::new(0).unwrap().get(), 0);
    assert_rejected::<UnixMillis>(json!(0));
    let bad = [
        json!(-1),
        json!(true),
        json!(false),
        json!(2.0),
        json!("2"),
        Value::Null,
        json!(u64::MAX),
    ];
    for invalid in bad {
        assert_rejected::<Generation>(invalid.clone());
        assert_rejected::<UnixMillis>(invalid.clone());
        for field in ["generation", "expiresAtUnixMs"] {
            let mut value = invocation();
            value[field] = invalid.clone();
            assert_rejected::<Invocation>(value);
        }
    }
    assert_eq!(
        Generation::new(MAX_WIRE_INTEGER).unwrap().checked_next(),
        Err(Error::InvalidGeneration)
    );
    assert_eq!(
        UnixMillis::new(MAX_WIRE_INTEGER).unwrap().checked_add(1),
        Err(Error::InvalidExpiration)
    );
    assert_eq!(
        UnixMillis::new(1).unwrap().checked_add(u64::MAX),
        Err(Error::InvalidExpiration)
    );
    assert_eq!(Generation::new(1).unwrap().checked_next().unwrap().get(), 2);
}

#[test]
fn echo_limit_counts_utf8_bytes_and_allows_empty() {
    assert!(EchoPayload::new("").is_ok());
    assert!(EchoPayload::new("x".repeat(256)).is_ok());
    assert!(EchoPayload::new("é".repeat(128)).is_ok());
    assert_eq!(EchoPayload::new("é".repeat(129)), Err(Error::InvalidText));
    assert_eq!(EchoPayload::new("x".repeat(257)), Err(Error::InvalidText));
    let mut value = invocation();
    value["arguments"]["text"] = json!("é".repeat(129));
    assert_rejected::<Invocation>(value);
    for value in [
        json!({"text":true}),
        json!({"text":"ok","argv":[]}),
        json!({}),
    ] {
        assert_rejected::<EchoPayload>(value);
    }
}

#[test]
fn no_post_accepts_or_serializes_device_identity() {
    fn check<T: DeserializeOwned + serde::Serialize>(body: Value) {
        let typed: T = serde_json::from_value(body.clone()).unwrap();
        assert_eq!(serde_json::to_value(typed).unwrap(), body);
        let mut extra = body;
        extra["deviceId"] = json!("device_1");
        assert_rejected::<T>(extra);
    }
    check::<RegisterRequest>(json!({"protocolVersion":9,"instanceId":"i"}));
    check::<HeartbeatRequest>(json!({"protocolVersion":9,"instanceId":"i"}));
    check::<ControlRequest>(json!({"protocolVersion":9,"action":"resume","expectedGeneration":2}));
    check::<SubmitRequest>(
        json!({"protocolVersion":9,"submissionId":"sub","requestId":"r","sessionId":"s","taskId":"t","toolId":"hefesto.echo","arguments":{"text":"hi"}}),
    );
    check::<NextRequest>(json!({"protocolVersion":9,"instanceId":"i","generation":2}));
    check::<ResultRequest>(
        json!({"protocolVersion":9,"instanceId":"i","generation":2,"invocationId":"v","output":{"text":"hi"}}),
    );
}

#[test]
fn closed_policy_cannot_be_overridden_by_metadata() {
    for tool in [
        "shell",
        "hefesto.shell",
        "hefesto.Echo",
        "echo",
        "hefesto.echo ",
    ] {
        let mut value = invocation();
        value["toolId"] = json!(tool);
        assert_rejected::<Invocation>(value);
    }
    for field in ["risk", "agent", "source", "approved", "argv"] {
        let mut value = invocation();
        value[field] = json!("trivial");
        assert_rejected::<Invocation>(value);
    }
    for action in ["Resume", "stop", "shell"] {
        assert_rejected::<ControlRequest>(
            json!({"protocolVersion":9,"action":action,"expectedGeneration":1}),
        );
    }
}

#[test]
fn status_validates_semantics_and_required_nulls() {
    let offline = json!({"protocolVersion":9,"deviceId":"d","instanceId":null,"generation":0,"suspended":true,"online":false,"activeInvocationId":null});
    assert!(serde_json::from_value::<Status>(offline.clone()).is_ok());
    let mut invalid = status();
    invalid["generation"] = json!(0);
    assert_rejected::<Status>(invalid);
    let mut invalid = offline.clone();
    invalid["online"] = json!(true);
    assert_rejected::<Status>(invalid);
    let mut invalid = offline.clone();
    invalid["suspended"] = json!(false);
    assert_rejected::<Status>(invalid);
    let mut invalid = offline;
    invalid["activeInvocationId"] = json!("v");
    assert_rejected::<Status>(invalid);
    let mut invalid = status();
    invalid["suspended"] = json!(true);
    invalid["activeInvocationId"] = json!("v");
    assert_rejected::<Status>(invalid);
    for flag in ["suspended", "online"] {
        let mut invalid = status();
        invalid[flag] = json!(1);
        assert_rejected::<Status>(invalid);
    }
}

#[test]
fn persisted_states_are_closed_and_nested_messages_are_strict() {
    for state in [
        "pending",
        "dispatched",
        "succeeded",
        "cancelled",
        "expired",
        "unknown",
    ] {
        assert!(serde_json::from_value::<InvocationResponse>(
            json!({"protocolVersion":9,"invocationId":"v","state":state})
        )
        .is_ok());
    }
    assert_rejected::<InvocationResponse>(
        json!({"protocolVersion":9,"invocationId":"v","state":"success"}),
    );
    let mut nested = invocation();
    nested["arguments"]["permission"] = json!("yes");
    assert_rejected::<NextResponse>(json!({"protocolVersion":9,"invocation":nested}));
    assert_rejected::<ResultRequest>(
        json!({"protocolVersion":9,"instanceId":"i","generation":1,"invocationId":"v","output":{"text":"hi","secret":"no"}}),
    );
}

#[test]
fn duplicate_keys_trailing_data_and_oversized_json_are_rejected() {
    for bytes in [
        br#"{"protocolVersion":9,"protocolVersion":9,"instanceId":"i"}"#.as_slice(),
        br#"{"protocolVersion":9,"instanceId":"i","instanceId":"j"}"#,
        br#"{"protocolVersion":9,"instanceId":"i"} {}"#,
        b"\xff",
    ] {
        assert_eq!(decode::<RegisterRequest>(bytes), Err(Error::InvalidJson));
    }
    let body = br#"{"protocolVersion":9,"instanceId":"i"}"#;
    let mut exact = body.to_vec();
    exact.resize(MAX_BODY_BYTES, b' ');
    assert!(decode::<RegisterRequest>(&exact).is_ok());
    exact.push(b' ');
    assert_eq!(
        decode::<RegisterRequest>(&exact),
        Err(Error::ResponseTooLarge)
    );
}

#[test]
fn write_y_rename_se_parsean_con_limites() {
    let write: SubmitRequest = serde_json::from_str(
        r#"{"protocolVersion":9,"submissionId":"sub-1","requestId":"req-1","sessionId":"ses-1","taskId":"tsk-1","toolId":"hefesto.write_file","arguments":{"path":"/Users/x/Documents/n.txt","content":"hola","expectedHash":null}}"#,
    )
    .unwrap();
    assert_eq!(write.tool_id, ToolId::WriteFile);
    let rename: SubmitRequest = serde_json::from_str(
        r#"{"protocolVersion":9,"submissionId":"sub-2","requestId":"req-1","sessionId":"ses-1","taskId":"tsk-2","toolId":"hefesto.rename","arguments":{"from":"/Users/x/Documents/a.txt","to":"/Users/x/Documents/b.txt"}}"#,
    )
    .unwrap();
    assert_eq!(rename.tool_id, ToolId::Rename);
    let info: SubmitRequest = serde_json::from_str(
        r#"{"protocolVersion":9,"submissionId":"sub-3","requestId":"req-1","sessionId":"ses-1","taskId":"tsk-3","toolId":"hefesto.file_info","arguments":{"path":"/Users/x/Documents/a.txt"}}"#,
    )
    .unwrap();
    assert_eq!(info.tool_id, ToolId::FileInfo);
}

#[test]
fn write_rechaza_hash_contenido_y_version_invalidos() {
    let base = r#"{"protocolVersion":9,"submissionId":"sub-1","requestId":"req-1","sessionId":"ses-1","taskId":"tsk-1","toolId":"hefesto.write_file","arguments":{"path":"/Users/x/Documents/n.txt","content":"hola","expectedHash":"%s"}}"#;
    assert!(serde_json::from_str::<SubmitRequest>(&base.replace("%s", "ABC")).is_err());
    assert!(serde_json::from_str::<SubmitRequest>(&base.replace("%s", &"a".repeat(63))).is_err());
    let big = "x".repeat(16 * 1024 + 1);
    let content = format!(
        r#"{{"protocolVersion":9,"submissionId":"sub-1","requestId":"req-1","sessionId":"ses-1","taskId":"tsk-1","toolId":"hefesto.write_file","arguments":{{"path":"/Users/x/Documents/n.txt","content":"{big}","expectedHash":null}}}}"#
    );
    assert!(serde_json::from_str::<SubmitRequest>(&content).is_err());
    let v2 = base
        .replace("%s", "null")
        .replace("\"protocolVersion\":7", "\"protocolVersion\":2");
    assert!(serde_json::from_str::<SubmitRequest>(&v2).is_err());
}

#[test]
fn la_salida_tipificada_se_parsea_y_se_serializa() {
    let info: ResultRequest = serde_json::from_str(
        r#"{"protocolVersion":9,"instanceId":"instance-1","generation":1,"invocationId":"inv-1","output":{"exists":true,"size":12,"sha256":"0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"}}"#,
    )
    .unwrap();
    assert!(matches!(info.output, OutputPayload::Info(_)));
    let text = OutputPayload::text("hola").unwrap();
    assert_eq!(text.text_value(), Some("hola"));
    let json = serde_json::to_string(&text).unwrap();
    assert_eq!(json, r#"{"text":"hola"}"#);
}

#[test]
fn teclado_v7_aterriza_en_su_variante_sin_robar_apps() {
    let typed: ToolArguments = serde_json::from_str(r#"{"action":"type","text":"hola"}"#).unwrap();
    assert_eq!(
        typed,
        ToolArguments::Keyboard(KeyboardPayload {
            action: KeyboardAction::Type,
            text: Some("hola".to_owned()),
            combo: None,
        })
    );
    let combo: ToolArguments =
        serde_json::from_str(r#"{"action":"combo","combo":"cmd+s"}"#).unwrap();
    assert!(matches!(
        combo,
        ToolArguments::Keyboard(KeyboardPayload {
            action: KeyboardAction::Combo,
            ..
        })
    ));
    let list: ToolArguments = serde_json::from_str(r#"{"action":"list","query":"saf"}"#).unwrap();
    assert!(matches!(list, ToolArguments::Apps(_)));
}

#[test]
fn media_v7_aterriza_en_su_variante_sin_robar_teclado_ni_apps() {
    let volume: ToolArguments =
        serde_json::from_str(r#"{"action":"volume_up","count":3}"#).unwrap();
    assert_eq!(
        volume,
        ToolArguments::Media(MediaPayload {
            action: MediaAction::VolumeUp,
            count: Some(3),
            level: None,
        })
    );
    let level: ToolArguments =
        serde_json::from_str(r#"{"action":"volume_set","level":30}"#).unwrap();
    assert_eq!(
        level,
        ToolArguments::Media(MediaPayload {
            action: MediaAction::VolumeSet,
            count: None,
            level: Some(30),
        })
    );
    let typed: ToolArguments = serde_json::from_str(r#"{"action":"type","text":"hola"}"#).unwrap();
    assert!(matches!(typed, ToolArguments::Keyboard(_)));
    let apps: ToolArguments = serde_json::from_str(r#"{"action":"list"}"#).unwrap();
    assert!(matches!(apps, ToolArguments::Apps(_)));
}

#[test]
fn ventanas_v7_aterrizan_en_su_variante_sin_robar_apps() {
    let list: ToolArguments = serde_json::from_str(r#"{"action":"list_windows"}"#).unwrap();
    assert!(matches!(list, ToolArguments::Windows(_)));
    let move_it: ToolArguments =
        serde_json::from_str(r#"{"action":"move_window","app":"TextEdit","x":10,"y":20}"#).unwrap();
    assert_eq!(
        move_it,
        ToolArguments::Windows(WindowsPayload {
            action: WindowAction::MoveWindow,
            app: Some("TextEdit".to_owned()),
            title: None,
            index: None,
            x: Some(10),
            y: Some(20),
            width: None,
            height: None,
            place: None,
            screen: None,
        })
    );
    let apps: ToolArguments = serde_json::from_str(r#"{"action":"list"}"#).unwrap();
    assert!(matches!(apps, ToolArguments::Apps(_)));
}

#[test]
fn ventanas_aceptan_place_solo_en_move() {
    let placed: ToolArguments =
        serde_json::from_str(r#"{"action":"move_window","app":"Atlas","place":"left"}"#).unwrap();
    assert_eq!(
        placed,
        ToolArguments::Windows(WindowsPayload {
            action: WindowAction::MoveWindow,
            app: Some("Atlas".to_owned()),
            title: None,
            index: None,
            x: None,
            y: None,
            width: None,
            height: None,
            place: Some(WindowPlace::Left),
            screen: None,
        })
    );
    let invalid = serde_json::from_str::<ToolArguments>(
        r#"{"action":"move_window","app":"Atlas","place":"top"}"#,
    );
    assert!(invalid.is_err());
}

#[test]
fn ventanas_aceptan_screen_cerrado() {
    let placed: ToolArguments = serde_json::from_str(
        r#"{"action":"move_window","app":"Atlas","place":"center","screen":"retina"}"#,
    )
    .unwrap();
    assert_eq!(
        placed,
        ToolArguments::Windows(WindowsPayload {
            action: WindowAction::MoveWindow,
            app: Some("Atlas".to_owned()),
            title: None,
            index: None,
            x: None,
            y: None,
            width: None,
            height: None,
            place: Some(WindowPlace::Center),
            screen: Some(WindowScreen::Retina),
        })
    );
    for invalid in [
        r#"{"action":"move_window","app":"Atlas","screen":"tercera"}"#,
        r#"{"action":"move_window","app":"Atlas","screen":""}"#,
    ] {
        assert!(
            serde_json::from_str::<ToolArguments>(invalid).is_err(),
            "{invalid}"
        );
    }
}

#[test]
fn open_url_aterriza_en_su_variante_y_valida_esquema() {
    let typed: ToolArguments = serde_json::from_str(r#"{"url":"https://example.com/x"}"#).unwrap();
    assert_eq!(
        typed,
        ToolArguments::OpenUrl(OpenUrlPayload {
            url: WebUrl::new("https://example.com/x").unwrap(),
        })
    );
    let id: ToolId = serde_json::from_str(r#""hefesto.open_url""#).unwrap();
    assert_eq!(id, ToolId::OpenUrl);
    for invalid in [
        r#"{"url":"ftp://example.com"}"#,
        r#"{"url":"file:///etc/passwd"}"#,
        r#"{"url":"http://"}"#,
        r#"{"url":""}"#,
        r#"{"url":"https://example.com","text":"x"}"#,
    ] {
        assert!(
            serde_json::from_str::<ToolArguments>(invalid).is_err(),
            "aceptó {invalid}"
        );
    }
}

#[test]
fn system_v8_aterriza_en_su_variante_sin_robar_otras_acciones() {
    let disk: ToolArguments = serde_json::from_str(r#"{"action":"disk"}"#).unwrap();
    assert_eq!(
        disk,
        ToolArguments::System(SystemPayload {
            action: SystemAction::Disk
        })
    );
    let os: ToolArguments = serde_json::from_str(r#"{"action":"os"}"#).unwrap();
    assert!(matches!(
        os,
        ToolArguments::System(SystemPayload {
            action: SystemAction::Os
        })
    ));
    let id: ToolId = serde_json::from_str(r#""hefesto.system""#).unwrap();
    assert_eq!(id, ToolId::System);
    let list: ToolArguments = serde_json::from_str(r#"{"action":"list"}"#).unwrap();
    assert!(matches!(list, ToolArguments::Apps(_)));
    let windows: ToolArguments = serde_json::from_str(r#"{"action":"list_windows"}"#).unwrap();
    assert!(matches!(windows, ToolArguments::Windows(_)));
    assert!(
        serde_json::from_str::<ToolArguments>(r#"{"action":"disk","path":"/etc/hosts"}"#).is_err()
    );
}

#[test]
fn terminal_y_captura_v9_aterrizan_en_sus_variantes() {
    let terminal: ToolArguments =
        serde_json::from_str(r#"{"program":"/bin/ls","args":["-la","/tmp"]}"#).unwrap();
    assert_eq!(
        terminal,
        ToolArguments::Terminal(TerminalPayload {
            program: "/bin/ls".to_owned(),
            args: vec!["-la".to_owned(), "/tmp".to_owned()],
        })
    );
    let capture: ToolArguments = serde_json::from_str(r#"{"target":"screen"}"#).unwrap();
    assert_eq!(
        capture,
        ToolArguments::Capture(CapturePayload {
            target: CaptureTarget::Screen
        })
    );
    let terminal_id: ToolId = serde_json::from_str(r#""hefesto.terminal""#).unwrap();
    assert_eq!(terminal_id, ToolId::Terminal);
    let capture_id: ToolId = serde_json::from_str(r#""hefesto.capture""#).unwrap();
    assert_eq!(capture_id, ToolId::Capture);
    assert!(serde_json::from_str::<ToolArguments>(
        r#"{"program":"/bin/ls","args":["-la"],"cwd":"/"}"#
    )
    .is_err());
    assert!(serde_json::from_str::<ToolArguments>(r#"{"target":"window"}"#).is_err());
}
