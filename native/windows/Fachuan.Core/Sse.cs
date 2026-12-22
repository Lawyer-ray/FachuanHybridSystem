using System.Text;

namespace Fachuan.Core;

/// <summary>
/// Incremental SSE frame parser. Bytes are assembled into lines at 0x0A, so
/// multi-byte UTF-8 characters split across network chunks are decoded only
/// after the whole line is available.
/// </summary>
public sealed class SseDecoder
{
    private readonly List<byte> _lineBytes = new();
    private readonly List<string> _dataLines = new();
    private long? _frameId;

    /// <summary>Feed arbitrary byte chunks; returns frames completed by this chunk.</summary>
    public List<SseFrame> Push(byte[] chunk)
    {
        var frames = new List<SseFrame>();
        foreach (var b in chunk)
        {
            if (b == 0x0A)
            {
                var line = DecodeLine(_lineBytes);
                var frame = ConsumeLine(line);
                if (frame != null) frames.Add(frame);
                _lineBytes.Clear();
            }
            else
            {
                _lineBytes.Add(b);
            }
        }
        return frames;
    }

    /// <summary>Flush an unterminated final line and any residual frame at EOF.</summary>
    public List<SseFrame> Finish()
    {
        var frames = new List<SseFrame>();
        if (_lineBytes.Count > 0)
        {
            var line = DecodeLine(_lineBytes);
            var frame = ConsumeLine(line);
            if (frame != null) frames.Add(frame);
            _lineBytes.Clear();
        }
        var residual = Dispatch();
        if (residual != null) frames.Add(residual);
        return frames;
    }

    private SseFrame? ConsumeLine(string line)
    {
        if (line.Length == 0) return Dispatch();
        if (line[0] == ':') return null;

        string field;
        string value;
        var colon = line.IndexOf(':');
        if (colon >= 0)
        {
            field = line[..colon];
            value = line[(colon + 1)..];
            if (value.StartsWith(' ')) value = value[1..];
        }
        else
        {
            field = line;
            value = "";
        }

        switch (field)
        {
            case "id":
                if (long.TryParse(value.Trim(), out var id)) _frameId = id;
                break;
            case "data":
                _dataLines.Add(value);
                break;
            // The frame type comes from the JSON `type` field; ignore `event:`.
        }
        return null;
    }

    /// <summary>Malformed frames are skipped without terminating the stream.</summary>
    private SseFrame? Dispatch()
    {
        if (_dataLines.Count == 0)
        {
            _frameId = null;
            return null;
        }
        var payload = string.Join("\n", _dataLines);
        var id = _frameId;
        _frameId = null;
        _dataLines.Clear();
        try
        {
            return new SseFrame { Id = id, Event = AgentStreamEvent.Parse(payload) };
        }
        catch (FachuanException)
        {
            return null;
        }
    }

    private static string DecodeLine(List<byte> bytes)
    {
        var count = bytes.Count;
        if (count > 0 && bytes[count - 1] == 0x0D) count--;
        if (count == 0) return "";
        var line = Encoding.UTF8.GetString(bytes.ToArray(), 0, count);
        if (line.StartsWith('\uFEFF')) line = line[1..];
        return line;
    }
}
