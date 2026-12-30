import Foundation

#if canImport(ShazamKit) && canImport(AVFoundation)
  import AVFoundation
  import ShazamKit
#endif

/// Live `ShazamKit` + `AVAudioFile` slice matcher for macOS.
public struct LiveShazamSliceMatcher: ShazamSliceMatching {
  /// Maximum `.shazamsignature` file size loaded into memory (16 MiB).
  public static let maxSignatureBytes = 16 * 1024 * 1024

  public init() {}

  /// Compute `(startFrame, availableFrames)` for a slice, returning `nil` for non-finite,
  /// out-of-range, or overflowing inputs.
  static func sliceFrameBounds(
    sampleRate: Double,
    fileLength: Int64,
    startSeconds: Double,
    durationSeconds: Double
  ) -> (startFrame: Int64, availableFrames: UInt32)? {
    guard sampleRate.isFinite, sampleRate > 0, fileLength > 0,
      startSeconds.isFinite, durationSeconds.isFinite, durationSeconds > 0
    else { return nil }
    let rawStart = max(0.0, startSeconds) * sampleRate
    guard rawStart.isFinite, rawStart < Double(fileLength) else { return nil }
    let startFrame = Int64(rawStart)
    guard startFrame >= 0, startFrame < fileLength
    else {  // coverage: ignore: Double-to-Int64 rounding guard
      return nil
    }
    let rawRequested = max(1.0, durationSeconds * sampleRate)
    guard rawRequested.isFinite, rawRequested <= Double(UInt32.max) else { return nil }
    let requestedFrames = UInt32(rawRequested)
    let remainingFrames = fileLength - startFrame
    let clampedFrames = min(Int64(requestedFrames), remainingFrames)
    let minRequired = 3.0 * sampleRate
    guard clampedFrames > 0, clampedFrames <= Int64(UInt32.max),
      minRequired.isFinite, minRequired <= Double(UInt32.max),
      UInt32(clampedFrames) >= UInt32(minRequired)
    else { return nil }
    return (startFrame, UInt32(clampedFrames))
  }

  /// Compute output frame capacity for sample-rate conversion, or `nil` on non-finite / overflow.
  static func convertedFrameCapacity(
    inputFrames: UInt32,
    inputSampleRate: Double,
    targetSampleRate: Double
  ) -> UInt32? {
    guard inputSampleRate.isFinite, inputSampleRate > 0,
      targetSampleRate.isFinite, targetSampleRate > 0
    else { return nil }
    let scaled = (Double(inputFrames) * (targetSampleRate / inputSampleRate)).rounded(.up)
    guard scaled.isFinite, scaled >= 0, scaled <= Double(UInt32.max - 64) else { return nil }
    return UInt32(scaled) + 64
  }

  #if canImport(ShazamKit) && canImport(AVFoundation)
    public func matchSliceOffsetSeconds(  // coverage: ignore: live ShazamKit/AVAudioFile seam
      audioURL: URL,
      signatureURL: URL,
      sliceStartSeconds: Double,
      sliceDurationSeconds: Double
    ) async -> Double? {
      await matchFirstOffsetSeconds(
        audioURL: audioURL,
        signatureURL: signatureURL,
        sliceStarts: [sliceStartSeconds],
        sliceDurationSeconds: sliceDurationSeconds
      )?.canonicalOffset
    }

    public func matchFirstOffsetSeconds(  // coverage: ignore: live ShazamKit/AVAudioFile seam
      audioURL: URL,
      signatureURL: URL,
      sliceStarts: [Double],
      sliceDurationSeconds: Double
    ) async -> (sliceStart: Double, canonicalOffset: Double)? {
      do {
        guard let catalog = try Self.loadCatalog(from: signatureURL) else { return nil }
        let audioFile = try AVAudioFile(forReading: audioURL)
        for sliceStart in sliceStarts {
          try Task.checkCancellation()
          guard
            let monoBuffer = try Self.readMonoSlice(
              from: audioFile,
              startSeconds: sliceStart,
              durationSeconds: sliceDurationSeconds
            )
          else { continue }
          let canonicalOffset = try await Self.matchBuffer(monoBuffer, against: catalog)
          if let canonicalOffset,
            ShazamTranscriptAligner.isValidMatch(
              sliceStart: sliceStart,
              canonicalOffset: canonicalOffset
            )
          {
            return (sliceStart, canonicalOffset)
          }
        }
        return nil
      } catch {
        return nil
      }
    }

    private static func matchBuffer(  // coverage: ignore: live ShazamKit/AVAudioFile seam
      _ monoBuffer: AVAudioPCMBuffer,
      against catalog: SHCustomCatalog
    ) async throws -> Double? {
      let generator = SHSignatureGenerator()
      try generator.append(monoBuffer, at: nil)
      let querySignature = generator.signature()

      let session = SHSession(catalog: catalog)
      let delegate = SingleMatchSessionDelegate()
      session.delegate = delegate
      let result = await withTaskCancellationHandler {  // coverage: ignore: live ShazamKit
        await withCheckedContinuation { continuation in  // coverage: ignore: live ShazamKit
          delegate.start(continuation: continuation, session: session, signature: querySignature)
        }
      } onCancel: {  // coverage: ignore: live ShazamKit
        delegate.cancel()
      }
      delegate.clear()
      return result
    }

    private static func readMonoSlice(  // coverage: ignore: live ShazamKit/AVAudioFile seam
      from audioFile: AVAudioFile,
      startSeconds: Double,
      durationSeconds: Double
    ) throws -> AVAudioPCMBuffer? {
      let format = audioFile.processingFormat
      guard
        let bounds = Self.sliceFrameBounds(
          sampleRate: format.sampleRate,
          fileLength: audioFile.length,
          startSeconds: startSeconds,
          durationSeconds: durationSeconds
        ),
        let buffer = AVAudioPCMBuffer(pcmFormat: format, frameCapacity: bounds.availableFrames)
      else { return nil }
      audioFile.framePosition = bounds.startFrame
      try audioFile.read(into: buffer, frameCount: bounds.availableFrames)
      return Self.toMonoPCM(buffer)
    }

    private static func loadCatalog(  // coverage: ignore: live ShazamKit/AVAudioFile seam
      from signatureURL: URL
    ) throws -> SHCustomCatalog? {
      guard let data = BoundedFileReader.readData(at: signatureURL, maxBytes: maxSignatureBytes)
      else { return nil }
      let referenceSignature: SHSignature?
      if let rawSignature = try? SHSignature(dataRepresentation: data) {
        referenceSignature = rawSignature
      } else {
        referenceSignature = try NSKeyedUnarchiver.unarchivedObject(
          ofClass: SHSignature.self,
          from: data
        )
      }
      guard let referenceSignature else { return nil }
      let catalog = SHCustomCatalog()
      try catalog.addReferenceSignature(
        referenceSignature,
        representing: [SHMediaItem(properties: [:])]
      )
      return catalog
    }

    private static func toMonoPCM(  // coverage: ignore: live ShazamKit/AVAudioFile seam
      _ buffer: AVAudioPCMBuffer
    ) -> AVAudioPCMBuffer? {
      let supportedRates: Set<Double> = [16_000, 32_000, 44_100, 48_000]
      if buffer.format.channelCount == 1, supportedRates.contains(buffer.format.sampleRate) {
        return buffer
      }
      let targetRate =
        supportedRates.contains(buffer.format.sampleRate) ? buffer.format.sampleRate : 44_100
      guard
        let monoFormat = AVAudioFormat(
          standardFormatWithSampleRate: targetRate,
          channels: 1
        ),
        let converter = AVAudioConverter(from: buffer.format, to: monoFormat)
      else { return nil }
      converter.downmix = true
      guard
        let outFrames = Self.convertedFrameCapacity(
          inputFrames: buffer.frameLength,
          inputSampleRate: buffer.format.sampleRate,
          targetSampleRate: targetRate
        ),
        let output = AVAudioPCMBuffer(pcmFormat: monoFormat, frameCapacity: outFrames)
      else { return nil }
      var provided = false
      var convertError: NSError?
      let status = converter.convert(
        to: output,
        error: &convertError
      ) { _, outStatus in  // coverage: ignore: live AVAudio
        if provided {  // coverage: ignore: live AVAudio
          outStatus.pointee = .endOfStream
          return nil
        }  // coverage: ignore: live AVAudio
        provided = true
        outStatus.pointee = .haveData
        return buffer
      }
      guard convertError == nil, status != .error, output.frameLength > 0 else { return nil }
      return output
    }
  #else
    public func matchSliceOffsetSeconds(
      audioURL: URL,
      signatureURL: URL,
      sliceStartSeconds: Double,
      sliceDurationSeconds: Double
    ) async -> Double? {
      nil
    }
  #endif
}

#if canImport(ShazamKit) && canImport(AVFoundation)
  private final class SingleMatchSessionDelegate: NSObject, SHSessionDelegate, @unchecked Sendable {
    private let lock = NSLock()  // coverage: ignore: live ShazamKit
    private var continuation: CheckedContinuation<Double?, Never>?
    private var session: SHSession?
    private var canceled = false  // coverage: ignore: live ShazamKit

    func start(  // coverage: ignore: live ShazamKit/AVAudioFile seam
      continuation: CheckedContinuation<Double?, Never>,
      session: SHSession,
      signature: SHSignature
    ) {
      lock.lock()
      if canceled {
        lock.unlock()
        continuation.resume(returning: nil)
        return
      }
      self.continuation = continuation
      self.session = session
      lock.unlock()
      DispatchQueue.global().asyncAfter(
        deadline: .now() + 5.0
      ) { [weak self] in  // coverage: ignore: live ShazamKit
        self?.finish(with: nil)
      }
      session.match(signature)
    }

    func cancel() {  // coverage: ignore: live ShazamKit/AVAudioFile seam
      lock.lock()
      canceled = true
      lock.unlock()
      finish(with: nil)
    }

    func clear() {  // coverage: ignore: live ShazamKit/AVAudioFile seam
      lock.lock()
      continuation = nil
      session = nil
      lock.unlock()
    }

    func session(  // coverage: ignore: live ShazamKit/AVAudioFile seam
      _ session: SHSession,
      didFind match: SHMatch
    ) {
      finish(with: match.mediaItems.first?.matchOffset)
    }

    func session(  // coverage: ignore: live ShazamKit/AVAudioFile seam
      _ session: SHSession,
      didNotFindMatchFor signature: SHSignature,
      error: (any Error)?
    ) {
      finish(with: nil)
    }

    private func finish(  // coverage: ignore: live ShazamKit seam
      with offset: Double?
    ) {
      lock.lock()
      let pending = continuation
      continuation = nil
      session = nil
      lock.unlock()
      pending?.resume(returning: offset)
    }
  }
#endif
