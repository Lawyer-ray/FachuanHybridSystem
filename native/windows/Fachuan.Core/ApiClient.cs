using System.Net.Http.Headers;
using System.Text;
using System.Text.Json;

namespace Fachuan.Core;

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

    private async Task<HttpResponseMessage> SendAsync(HttpRequestMessage req, CancellationToken ct)
    {
        try
        {
            // ResponseContentRead (not HeadersRead): HttpClient.Timeout must also cover reading the
            // JSON/upload response body, otherwise a backend that stalls after headers hangs a store
            // call forever with its state flag stuck (e.g. IsSubmitting / IsLoadingHistory).
            return await _http.SendAsync(req, HttpCompletionOption.ResponseContentRead, ct);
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
