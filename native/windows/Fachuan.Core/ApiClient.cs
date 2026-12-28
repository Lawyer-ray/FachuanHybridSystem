using System.Net.Http.Headers;
using System.Text;
using System.Text.Json;

namespace Fachuan.Core;

/// <summary>
/// A raw (non-JSON) download: body plus the two response headers the preview callers need.
/// <see cref="Mime"/> is the bare media type (<c>text/html</c>, no parameters), or
/// <c>application/octet-stream</c> when the server sent none.
/// </summary>
public sealed record RawResponse(byte[] Body, string Mime, string? LastModified, int Status);

/// <summary>
/// JSON API client with Bearer injection and one-shot 401 refresh/replay.
/// </summary>
public sealed class ApiClient : IDisposable
{
    private readonly string _baseUrl;
    private readonly ITokenStore _tokenStore;
    private readonly HttpClient _http;
    private readonly bool _ownsHttp;

    public ApiClient(string baseUrl, ITokenStore tokenStore, HttpClient? http = null)
    {
        _baseUrl = baseUrl.TrimEnd('/');
        _tokenStore = tokenStore;
        _ownsHttp = http == null;
        _http = http ?? FachuanHttp.CreateClient(TimeSpan.FromMinutes(5));
    }

    public void Dispose()
    {
        if (_ownsHttp) _http.Dispose();
    }

    /// <summary>Size ceiling for <see cref="GetRawAsync"/>; above it the download is refused.</summary>
    public int MaxRawResponseBytes { get; init; } = 50 * 1024 * 1024;

    public string BaseUrl => _baseUrl;

    public ITokenStore TokenStore => _tokenStore;

    public HttpClient Http => _http;

    public Uri BuildUrl(string path, IDictionary<string, string>? query = null)
    {
        var trimmed = path.TrimStart('/');
        var url = $"{_baseUrl}/{trimmed}";
        if (query != null && query.Count > 0)
        {
            var parts = new List<string>(query.Count);
            foreach (var kv in query)
            {
                if (string.IsNullOrEmpty(kv.Value)) continue;
                parts.Add(Uri.EscapeDataString(kv.Key) + "=" + Uri.EscapeDataString(kv.Value));
            }
            if (parts.Count > 0) url += "?" + string.Join("&", parts);
        }
        return new Uri(url);
    }

    public Task<T?> GetAsync<T>(string path, IDictionary<string, string>? query = null, CancellationToken ct = default)
        where T : class =>
        RequestJsonAsync<T>(HttpMethod.Get, path, query, null, ct);

    public Task<T?> PostAsync<T>(string path, object? body, CancellationToken ct = default) where T : class =>
        RequestJsonAsync<T>(HttpMethod.Post, path, null, body, ct);

    public Task<T?> PostEmptyAsync<T>(string path, CancellationToken ct = default) where T : class =>
        RequestJsonAsync<T>(HttpMethod.Post, path, null, null, ct);

    public Task<T?> PatchAsync<T>(string path, object body, CancellationToken ct = default) where T : class =>
        RequestJsonAsync<T>(HttpMethod.Patch, path, null, body, ct);

    public Task<T?> DeleteAsync<T>(string path, CancellationToken ct = default) where T : class =>
        RequestJsonAsync<T>(HttpMethod.Delete, path, null, null, ct);

    public Task<T?> PutAsync<T>(string path, object body, CancellationToken ct = default) where T : class =>
        RequestJsonAsync<T>(HttpMethod.Put, path, null, body, ct);

    /// <summary>
    /// DELETE for endpoints whose success carries no payload (<c>DELETE /agent/skills/{key}</c>
    /// answers 204). A 200 with an empty or JSON body also counts as success, so the same call
    /// works for <c>DELETE /agent/mcp-servers/{id}</c> (<c>{"deleted":true}</c>); use
    /// <see cref="DeleteAsync{T}"/> instead when the receipt body is actually needed.
    /// </summary>
    public Task DeleteVoidAsync(string path, CancellationToken ct = default) =>
        RequestVoidAsync(HttpMethod.Delete, path, ct);

    /// <summary>
    /// Raw GET (file downloads): Bearer injection plus the same one-shot 401 refresh/replay as the
    /// JSON verbs. The body is streamed against <see cref="MaxRawResponseBytes"/> so a runaway
    /// response cannot exhaust memory. Danger classification (inline HTML/SVG) is the caller's
    /// policy, not the transport's — see <see cref="DownloadedFolderFile.FromRaw"/>.
    /// </summary>
    public async Task<RawResponse> GetRawAsync(string path, IDictionary<string, string>? query = null,
        CancellationToken ct = default)
    {
        var url = BuildUrl(path, query);
        var access = await _tokenStore.AccessTokenAsync(ct);

        for (var attempt = 0; attempt < 2; attempt++)
        {
            using var req = new HttpRequestMessage(HttpMethod.Get, url);
            if (!string.IsNullOrEmpty(access))
            {
                req.Headers.Authorization = new AuthenticationHeaderValue("Bearer", access);
            }
            using var resp = await SendAsync(req, HttpCompletionOption.ResponseHeadersRead, ct);
            if (resp.StatusCode == System.Net.HttpStatusCode.Unauthorized)
            {
                if (attempt == 0)
                {
                    var refreshed = await _tokenStore.RefreshTokensAsync(ct);
                    access = refreshed.Access;
                    continue;
                }
                throw FachuanException.Unauthorized();
            }
            if (!resp.IsSuccessStatusCode)
            {
                // Deliberately not reading the error body: it is business data and FachuanException
                // must stay free of it.
                throw FachuanException.Http((int)resp.StatusCode);
            }
            var body = await ReadBytesCappedAsync(resp, MaxRawResponseBytes, ct);
            var mime = resp.Content.Headers.ContentType?.MediaType;
            var lastModified = resp.Content.Headers.TryGetValues("Last-Modified", out var values)
                ? values.FirstOrDefault()?.Trim()
                : null;
            return new RawResponse(
                body,
                string.IsNullOrWhiteSpace(mime) ? "application/octet-stream" : mime.Trim().ToLowerInvariant(),
                lastModified,
                (int)resp.StatusCode);
        }
        throw FachuanException.Unauthorized();
    }

    public async Task<T?> UploadAsync<T>(string path, string filename, string mime, byte[] data, CancellationToken ct = default)
        where T : class
    {
        var url = BuildUrl(path);
        var safeName = SanitizeFilename(filename);
        var safeMime = string.IsNullOrWhiteSpace(mime) ? "application/octet-stream" : mime.Replace("\r", "").Replace("\n", "");
        var access = await _tokenStore.AccessTokenAsync(ct);

        for (var attempt = 0; attempt < 2; attempt++)
        {
            using var form = new MultipartFormDataContent();
            var fileContent = new ByteArrayContent(data);
            fileContent.Headers.ContentType = MediaTypeHeaderValue.Parse(safeMime);
            form.Add(fileContent, "file", safeName);

            using var req = new HttpRequestMessage(HttpMethod.Post, url) { Content = form };
            req.Headers.Accept.Add(new MediaTypeWithQualityHeaderValue("application/json"));
            if (!string.IsNullOrEmpty(access))
            {
                req.Headers.Authorization = new AuthenticationHeaderValue("Bearer", access);
            }
            using var resp = await SendAsync(req, ct);
            if (resp.StatusCode == System.Net.HttpStatusCode.Unauthorized)
            {
                if (attempt == 0)
                {
                    var refreshed = await _tokenStore.RefreshTokensAsync(ct);
                    access = refreshed.Access;
                    continue;
                }
                throw FachuanException.Unauthorized();
            }
            if (!resp.IsSuccessStatusCode)
            {
                throw FachuanException.Http((int)resp.StatusCode);
            }
            return await ReadJsonAsync<T>(resp, ct);
        }
        throw FachuanException.Unauthorized();
    }

    // MARK: - Internals

    private async Task<T?> RequestJsonAsync<T>(HttpMethod method, string path, IDictionary<string, string>? query,
        object? body, CancellationToken ct) where T : class
    {
        var url = BuildUrl(path, query);
        var access = await _tokenStore.AccessTokenAsync(ct);

        for (var attempt = 0; attempt < 2; attempt++)
        {
            using var req = new HttpRequestMessage(method, url);
            req.Headers.Accept.Add(new MediaTypeWithQualityHeaderValue("application/json"));
            if (body != null)
            {
                var json = JsonSerializer.Serialize(body, FachuanJson.Options);
                req.Content = new StringContent(json, Encoding.UTF8, "application/json");
            }
            if (!string.IsNullOrEmpty(access))
            {
                req.Headers.Authorization = new AuthenticationHeaderValue("Bearer", access);
            }
            using var resp = await SendAsync(req, ct);
            if (resp.StatusCode == System.Net.HttpStatusCode.Unauthorized)
            {
                if (attempt == 0)
                {
                    var refreshed = await _tokenStore.RefreshTokensAsync(ct);
                    access = refreshed.Access;
                    continue;
                }
                throw FachuanException.Unauthorized();
            }
            if (!resp.IsSuccessStatusCode)
            {
                throw FachuanException.Http((int)resp.StatusCode);
            }
            return await ReadJsonAsync<T>(resp, ct);
        }
        throw FachuanException.Unauthorized();
    }

    private Task<HttpResponseMessage> SendAsync(HttpRequestMessage req, CancellationToken ct) =>
        // ResponseContentRead (not HeadersRead): HttpClient.Timeout must also cover reading the
        // JSON/upload response body, otherwise a backend that stalls after headers hangs a store
        // call forever with its state flag stuck (e.g. IsSubmitting / IsLoadingHistory).
        SendAsync(req, HttpCompletionOption.ResponseContentRead, ct);

    private async Task<HttpResponseMessage> SendAsync(HttpRequestMessage req, HttpCompletionOption completion, CancellationToken ct)
    {
        try
        {
            return await _http.SendAsync(req, completion, ct);
        }
        catch (OperationCanceledException) when (ct.IsCancellationRequested)
        {
            throw;
        }
        catch (ObjectDisposedException)
        {
            // HttpClient disposed while in flight (logout/close): surface as a FachuanException so
            // store callers' catch(FachuanException) paths handle it instead of faulting.
            throw FachuanException.Cancelled();
        }
        catch (Exception e) when (e is HttpRequestException or TaskCanceledException)
        {
            throw FachuanException.Network(e.Message);
        }
    }

    /// <summary>
    /// DELETE-shaped call whose success has no payload: 204 with no body, or 200 with an empty or
    /// JSON body, both count as success. Errors never echo the response body.
    /// </summary>
    private async Task RequestVoidAsync(HttpMethod method, string path, CancellationToken ct)
    {
        var url = BuildUrl(path);
        var access = await _tokenStore.AccessTokenAsync(ct);

        for (var attempt = 0; attempt < 2; attempt++)
        {
            using var req = new HttpRequestMessage(method, url);
            if (!string.IsNullOrEmpty(access))
            {
                req.Headers.Authorization = new AuthenticationHeaderValue("Bearer", access);
            }
            using var resp = await SendAsync(req, ct);
            if (resp.StatusCode == System.Net.HttpStatusCode.Unauthorized)
            {
                if (attempt == 0)
                {
                    var refreshed = await _tokenStore.RefreshTokensAsync(ct);
                    access = refreshed.Access;
                    continue;
                }
                throw FachuanException.Unauthorized();
            }
            if (!resp.IsSuccessStatusCode)
            {
                throw FachuanException.Http((int)resp.StatusCode);
            }
            return;
        }
        throw FachuanException.Unauthorized();
    }

    /// <summary>Reads a raw body, refusing anything over <paramref name="limit"/> bytes.</summary>
    private static async Task<byte[]> ReadBytesCappedAsync(HttpResponseMessage resp, int limit, CancellationToken ct)
    {
        if (resp.Content.Headers.ContentLength is { } declared && declared > limit)
        {
            throw FachuanException.InvalidResponse("响应体超出上限");
        }
        await using var stream = await resp.Content.ReadAsStreamAsync(ct);
        using var buffer = new MemoryStream();
        var chunk = new byte[81920];
        while (true)
        {
            var read = await stream.ReadAsync(chunk, ct);
            if (read <= 0) break;
            if (buffer.Length + read > limit) throw FachuanException.InvalidResponse("响应体超出上限");
            buffer.Write(chunk, 0, read);
        }
        return buffer.ToArray();
    }

    private static async Task<T?> ReadJsonAsync<T>(HttpResponseMessage resp, CancellationToken ct) where T : class
    {
        var text = await resp.Content.ReadAsStringAsync(ct);
        if (string.IsNullOrWhiteSpace(text)) return null;
        try
        {
            return JsonSerializer.Deserialize<T>(text, FachuanJson.Options);
        }
        catch (JsonException)
        {
            throw FachuanException.InvalidResponse("响应不是合法 JSON");
        }
    }

    public static string SanitizeFilename(string filename)
    {
        var sb = new StringBuilder();
        foreach (var ch in filename)
        {
            if (ch == '\r' || ch == '\n' || ch == '"' || ch == '\\' || ch == '/') sb.Append('_');
            // Control and Unicode format characters (bidi overrides like U+202E, zero-width) are
            // not visible but can disguise the extension ("合同\u202Egnp.exe"); drop them.
            else if (char.IsControl(ch) || System.Globalization.CharUnicodeInfo.GetUnicodeCategory(ch) == System.Globalization.UnicodeCategory.Format) continue;
            else sb.Append(ch);
        }
        var result = sb.ToString().Trim();
        return result.Length == 0 ? "file" : result;
    }
}
