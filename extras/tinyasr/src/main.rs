// SPDX-License-Identifier: GPL-3.0-or-later
use std::io::{self, Read};
use std::path::Path;

use tinyasr::{DEFAULT_BEAM, Models, SAMPLE_RATE, Transcription};

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let args: Vec<_> = std::env::args_os().skip(1).collect();
    let [model, vad, rate, language] = args.as_slice() else {
        return Err("Usage: freefall-tinyasr MODEL VAD RATE LANGUAGE < audio.pcm".into());
    };
    let rate: u32 = rate.to_str().ok_or("Invalid sample rate")?.parse()?;
    if !(8_000..=192_000).contains(&rate) {
        return Err("Unsupported sample rate".into());
    }
    let language = language.to_str().ok_or("Invalid language")?;
    let mut pcm = Vec::new();
    io::stdin().read_to_end(&mut pcm)?;
    let samples: Vec<_> = pcm
        .chunks_exact(2)
        .map(|pair| f32::from(i16::from_le_bytes([pair[0], pair[1]])) / 32768.0)
        .collect();
    let samples = if rate == SAMPLE_RATE {
        samples
    } else {
        let scale = f64::from(rate) / f64::from(SAMPLE_RATE);
        (0..(samples.len() as f64 / scale) as usize)
            .map(|index| {
                let position = index as f64 * scale;
                let left = position as usize;
                let right = (left + 1).min(samples.len() - 1);
                samples[left] + (samples[right] - samples[left]) * position.fract() as f32
            })
            .collect()
    };
    let mut models = Models::load_file(Path::new(model), Path::new(vad))?;
    let threads = std::thread::available_parallelism().map_or(1, |n| n.get().min(4));
    models.set_threads(threads);
    let mut transcription = Transcription::new(&models, &[language], DEFAULT_BEAM);
    transcription.push(&samples);
    transcription.finish();

    let mut text = String::new();
    for word in transcription.flatten() {
        if !text.is_empty() && !word.join {
            text.push(' ');
        }
        text.push_str(&word.text);
    }
    println!("{text}");
    Ok(())
}
