using System.Net;
using System.Net.Http.Json;
using System.Security.Claims;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.DependencyInjection.Extensions;
using Microsoft.Graph;
using Microsoft.Identity.Abstractions;
using Moq;
using Xunit;

public partial class TodoApiTests
{
    private readonly Mock<IAuthorizationHeaderProvider> headers = new(MockBehavior.Strict);
    private readonly GraphTransport transport = new();

    partial void ConfigureDownstream(IServiceCollection services)
    {
        headers.Setup(h => h.CreateAuthorizationHeaderAsync(
            It.Is<IEnumerable<string>>(s => s.SequenceEqual(new[] { "user.read" }, StringComparer.OrdinalIgnoreCase)),
            It.Is<AuthorizationHeaderProviderOptions>(o => o == null || !o.RequestAppToken),
            It.IsAny<ClaimsPrincipal>(), It.IsAny<CancellationToken>())).ReturnsAsync("Bearer local-token");
        services.Replace(ServiceDescriptor.Singleton(headers.Object));

        // Retain the sample's Graph authentication provider and URL; replace only the wire.
        var registration = services.Last(d => d.ServiceType == typeof(GraphServiceClient));
        services.Replace(ServiceDescriptor.Scoped(sp =>
        {
            var original = (GraphServiceClient)registration.ImplementationFactory(sp);
            return new GraphServiceClient(original.BaseUrl, original.AuthenticationProvider,
                new HttpProvider(transport, true, new Serializer()));
        }));
    }

    partial void ExpectedTitle(ref string title) => title += " (reader@example.test)";

    partial void VerifyDownstream()
    {
        Assert.Single(headers.Invocations);
        Assert.Equal(1, transport.Calls);
    }

    private sealed class GraphTransport : HttpMessageHandler
    {
        public int Calls { get; private set; }

        protected override Task<HttpResponseMessage> SendAsync(HttpRequestMessage request, CancellationToken token)
        {
            Assert.Equal(HttpMethod.Get, request.Method);
            Assert.Equal("https://graph.microsoft.com/v1.0/me", request.RequestUri.AbsoluteUri);
            Assert.Equal("Bearer local-token", request.Headers.Authorization?.ToString());
            Calls++;
            return Task.FromResult(new HttpResponseMessage(HttpStatusCode.OK)
            {
                Content = JsonContent.Create(new { userPrincipalName = "reader@example.test" }),
            });
        }
    }
}
