// Optional macOS integration check. No player UI, no network, no human-review claims.
import AVFoundation
import Foundation

enum PlaybackError: Error {
    case unavailable, missingTrack, readerFailed, invalidSample, unexpectedCount
}

func decode(_ asset: AVURLAsset, _ type: AVMediaType) async throws -> Int {
    guard let track = try await asset.loadTracks(withMediaType: type).first else {
        throw PlaybackError.missingTrack
    }
    let settings: [String: Any] = type == .video
        ? [kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_420YpCbCr10BiPlanarVideoRange]
        : [AVFormatIDKey: kAudioFormatLinearPCM]
    let reader = try AVAssetReader(asset: asset)
    let output = AVAssetReaderTrackOutput(track: track, outputSettings: settings)
    guard reader.canAdd(output) else { throw PlaybackError.readerFailed }
    reader.add(output)
    guard reader.startReading() else { throw reader.error ?? PlaybackError.readerFailed }
    var count = 0
    var last = -Double.infinity
    while let sample = output.copyNextSampleBuffer() {
        let time = CMSampleBufferGetPresentationTimeStamp(sample).seconds
        guard time > last, type != .video || CMSampleBufferGetImageBuffer(sample) != nil else {
            throw PlaybackError.invalidSample
        }
        last = time
        count += CMSampleBufferGetNumSamples(sample)
    }
    guard reader.status == .completed else { throw reader.error ?? PlaybackError.readerFailed }
    return count
}

do {
    let asset = AVURLAsset(url: URL(fileURLWithPath: CommandLine.arguments[1]))
    let (playable, readable) = try await asset.load(.isPlayable, .isReadable)
    guard playable && readable else { throw PlaybackError.unavailable }
    let frames = try await decode(asset, .video)
    let samples = try await decode(asset, .audio)
    guard frames == Int(CommandLine.arguments[2]), samples > 0 else { throw PlaybackError.unexpectedCount }
    print("AVFoundation decoded \(frames) frames and \(samples) audio samples per channel")
} catch {
    print("Playback check failed: \(error)")
    exit(1)
}
