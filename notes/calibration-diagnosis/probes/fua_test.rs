const MIN_MEDIA_GAP_NS: f64 = 3.0e6;

fn fua_reaches_media(gaps_ns: &[f64]) -> bool {
    gaps_ns.iter().copied().fold(f64::INFINITY, f64::min) >= MIN_MEDIA_GAP_NS
}

fn main() {
    // An Initio bridge that ignores FUA: repeats come back in about a millisecond.
    assert!(!fua_reaches_media(&[4.62e6, 1.00e6, 1.68e6, 4.33e6, 4.20e6]));
    // A drive that really went back to the medium waited for the sector to come round.
    assert!(fua_reaches_media(&[24.99e6, 25.00e6, 25.01e6]));
    // No evidence at all keeps the old answer.
    assert!(fua_reaches_media(&[]));
    // Boundary sanity: a single 2.9 ms gap is a cache, 3.1 ms is media.
    assert!(!fua_reaches_media(&[2.9e6]));
    assert!(fua_reaches_media(&[3.1e6]));
    println!("all fua_reaches_media cases pass");
}
