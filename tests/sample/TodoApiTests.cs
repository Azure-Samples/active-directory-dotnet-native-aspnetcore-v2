using System.IdentityModel.Tokens.Jwt;
using System.Net;
using System.Net.Http.Headers;
using System.Net.Http.Json;
using System.Security.Claims;
using System.Security.Cryptography;
using Microsoft.AspNetCore.Authentication.JwtBearer;
using Microsoft.AspNetCore.Hosting;
using Microsoft.AspNetCore.TestHost;
using Microsoft.Extensions.Configuration;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.IdentityModel.Protocols;
using Microsoft.IdentityModel.Protocols.OpenIdConnect;
using Microsoft.IdentityModel.Tokens;
using TodoListService;
using TodoListService.Models;
using Xunit;

public partial class TodoApiTests : IDisposable
{
    private const string Route = "/api/TodoList";
    private const string Tenant = "00000000-0000-0000-0000-000000000002";
    private const string ClientId = "00000000-0000-0000-0000-000000000001";
    private const string Issuer = "https://login.invalid/" + Tenant + "/v2.0";
    private readonly SymmetricSecurityKey signingKey = new(RandomNumberGenerator.GetBytes(32));
    private readonly TestServer server;
    private readonly HttpClient client;

    public TodoApiTests()
    {
        server = new TestServer(new WebHostBuilder()
            .ConfigureAppConfiguration(config => config.SetBasePath(AppContext.BaseDirectory)
                .AddJsonFile("appsettings.json")
                .AddInMemoryCollection(new Dictionary<string, string>
                {
                    ["AzureAd:Instance"] = "https://login.invalid/",
                    ["AzureAd:ClientId"] = ClientId,
                    ["AzureAd:TenantId"] = Tenant,
                }))
            .UseStartup<Startup>()
            .ConfigureTestServices(services =>
            {
                services.PostConfigure<JwtBearerOptions>(JwtBearerDefaults.AuthenticationScheme, options =>
                {
                    // Pin the issuer and its ephemeral signing key instead of fetching Entra metadata.
                    var metadata = new OpenIdConnectConfiguration { Issuer = Issuer };
                    metadata.SigningKeys.Add(signingKey);
                    options.ConfigurationManager = new StaticConfigurationManager<OpenIdConnectConfiguration>(metadata);
                    options.TokenValidationParameters.IssuerValidator = null;
                    options.TokenValidationParameters.ValidIssuer = Issuer;
                });
                ConfigureDownstream(services);
            }));
        client = server.CreateClient();
        client.BaseAddress = new Uri("https://localhost");
    }

    partial void ConfigureDownstream(IServiceCollection services);
    partial void VerifyDownstream();
    partial void ExpectedTitle(ref string title);

    private void Authenticate(string subject, string scope, SecurityKey key = null)
    {
        var claims = new[] { new Claim("sub", subject), new Claim("tid", Tenant),
            new Claim("scp", scope), new Claim("ver", "2.0") };
        var jwt = new JwtSecurityToken(Issuer, ClientId, claims, expires: DateTime.UtcNow.AddMinutes(5),
            signingCredentials: new SigningCredentials(key ?? signingKey, SecurityAlgorithms.HmacSha256));
        client.DefaultRequestHeaders.Authorization = new AuthenticationHeaderValue(
            "Bearer", new JwtSecurityTokenHandler().WriteToken(jwt));
    }

    [Fact]
    public async Task TokenSignedByUnknownKeyIsChallenged()
    {
        Authenticate("reader", "access_as_user", new SymmetricSecurityKey(RandomNumberGenerator.GetBytes(32)));
        using var response = await client.GetAsync(Route);
        Assert.Equal(HttpStatusCode.Unauthorized, response.StatusCode);
    }

    [Theory]
    [InlineData("GET")]
    [InlineData("POST")]
    public async Task AnonymousRequestsAreChallenged(string method)
    {
        using var request = new HttpRequestMessage(new HttpMethod(method), Route);
        using var response = await client.SendAsync(request);
        Assert.Equal(HttpStatusCode.Unauthorized, response.StatusCode);
    }

    [Theory]
    [InlineData("GET")]
    [InlineData("POST")]
    public async Task WrongDelegatedScopeIsForbidden(string method)
    {
        Authenticate("reader", "unrelated");
        using var request = new HttpRequestMessage(new HttpMethod(method), Route);
        using var response = await client.SendAsync(request);
        Assert.Equal(HttpStatusCode.Forbidden, response.StatusCode);
    }

    [Fact]
    public async Task DelegatedPostStoresTodoOnlyForAuthenticatedOwner()
    {
        var owner = Guid.NewGuid().ToString();
        var other = Guid.NewGuid().ToString();
        Authenticate(owner, "access_as_user");
        using var response = await client.PostAsJsonAsync(Route, new TodoItem { Owner = other, Title = "Buy milk" });
        response.EnsureSuccessStatusCode();

        var item = Assert.Single(await client.GetFromJsonAsync<TodoItem[]>(Route));
        string title = "Buy milk";
        ExpectedTitle(ref title);
        Assert.Equal(title, item.Title);
        Assert.Equal(owner, item.Owner);

        Authenticate(other, "access_as_user");
        Assert.Empty(await client.GetFromJsonAsync<TodoItem[]>(Route));
        VerifyDownstream();
    }

    public void Dispose()
    {
        client.Dispose();
        server.Dispose();
    }
}
