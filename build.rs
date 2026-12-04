use std::{env, io::ErrorKind, path::PathBuf, process::Command};

fn main() {
    println!("cargo:rerun-if-changed=ai_buddy.rc");
    println!("cargo:rerun-if-changed=assets/ai_buddy.ico");

    if env::var("CARGO_CFG_TARGET_OS").as_deref() != Ok("windows") {
        return;
    }

    let output = PathBuf::from(env::var_os("OUT_DIR").expect("Cargo provides OUT_DIR")).join(
        if env::var("CARGO_CFG_TARGET_ENV").as_deref() == Ok("gnu") {
            "ai_buddy_icon.o"
        } else {
            "ai_buddy_icon.res"
        },
    );

    let result = if env::var("CARGO_CFG_TARGET_ENV").as_deref() == Ok("gnu") {
        let windres = env::var_os("WINDRES").unwrap_or_else(|| "windres".into());
        Command::new(windres)
            .args(["-i", "ai_buddy.rc", "-O", "coff", "-o"])
            .arg(&output)
            .status()
    } else {
        let rc = env::var_os("RC").unwrap_or_else(|| "rc.exe".into());
        Command::new(rc)
            .args(["/nologo", "/fo"])
            .arg(&output)
            .arg("ai_buddy.rc")
            .status()
    };

    match result {
        Ok(status) if status.success() => {
            println!("cargo:rustc-link-arg-bins={}", output.display());
        }
        Ok(status) => panic!("Windows resource compiler exited with {status}"),
        Err(error) if error.kind() == ErrorKind::NotFound => {
            println!(
                "cargo:warning=No Windows resource compiler was found; the app and tray icons will still be shown, but the executable file icon will be omitted."
            );
        }
        Err(error) => panic!("Could not run the Windows resource compiler: {error}"),
    }
}
