#include <QtTest>
#include "forecastcontrol.h"
#include "weatherdatamonitor_p.h"
#include "potdengine.h"
#include "cachedprovider.h"

namespace WEATHER { Q_LOGGING_CATEGORY(CONTROLLER, "test.weather") }
Q_LOGGING_CATEGORY(WALLPAPERPOTD, "test.potd")

// Replace the transport with a counter; exercise real controller/data/timer code.
static int requests = 0;
WeatherDataMonitor::WeatherDataMonitor(QObject *parent) : QObject(parent) {}
WeatherDataMonitor::~WeatherDataMonitor() = default;
std::shared_ptr<WeatherDataMonitor> WeatherDataMonitor::instance()
{
    static auto monitor = std::shared_ptr<WeatherDataMonitor>(new WeatherDataMonitor);
    return monitor;
}
std::shared_ptr<ForecastData> WeatherDataMonitor::getForecastData(const QString &provider, const QString &place)
{
    return std::shared_ptr<ForecastData>(new ForecastData(provider, place));
}
void WeatherDataMonitor::updateForecastData(const std::shared_ptr<ForecastData> &) { ++requests; }
void WeatherDataMonitor::onWeatherDataRemoved(const QString &, const QString &) {}
void WeatherDataMonitor::onLocationDataRemoved(const QString &) {}

class RecoveryTest : public QObject
{
    Q_OBJECT
private Q_SLOTS:
    void weatherOutageAndRecovery()
    {
        ForecastControl control;
        control.setUpdateInterval(30);
        QVERIFY(control.setForecastLocation("envcan", "ON|s0000458"));
        auto data = control.m_forecastData;
        auto error = std::make_shared<Forecast>();
        error->setError();
        data->setForecast(error);
        QVERIFY(!data->lastUpdateTime().isValid());
        QCOMPARE(control.m_status.value(), ForecastControl::Timeout);
        QCOMPARE(control.m_retryTimer.interval(), 5000);
        QVERIFY(control.m_retryTimer.isActive());

        auto good = std::make_shared<Forecast>();
        data->setForecast(good);
        auto timestamp = data->lastUpdateTime();
        QVERIFY(timestamp.isValid());
        QVERIFY(!control.m_retryTimer.isActive());
        for (int delay : {5000, 10000, 20000, 40000, 60000, 60000}) {
            data->setForecast(error);
            QCOMPARE(data->forecast(), good);
            QCOMPARE(data->lastUpdateTime(), timestamp);
            QCOMPARE(control.m_status.value(), ForecastControl::Normal);
            QCOMPARE(control.m_retryTimer.interval(), delay);
            control.m_retryTimer.stop();
        }
        // Retry really requests data even if the retained forecast is fresh.
        data->setForecast(error);
        int before = requests;
        control.m_retryTimer.start(1);
        QTRY_COMPARE(requests, before + 1);
        data->setForecast(good);
        QCOMPARE(control.m_retrySeconds, 5);
        data->setForecast(error);
        control.setUpdateInterval(0);
        QVERIFY(!control.m_retryTimer.isActive());
        data->setForecast(error);
        QVERIFY(!control.m_retryTimer.isActive());
    }
    void wallpaperFirstLoadRetries()
    {
        // Missing metadata deterministically fails plugin creation on initial load.
        PotdClient client(KPluginMetaData{}, {});
        client.m_identifier = "x86-64-setup-recovery-test-missing";
        client.updateSource();
        QVERIFY(!client.m_loading);
        QVERIFY(client.m_retryTimer.isActive());
        QCOMPARE(client.m_retryTimer.interval(), 5000);
        // Exercise a retry through the event loop, then verify bounded backoff.
        client.m_retryTimer.start(1);
        QTRY_COMPARE(client.m_retryTimer.interval(), 10000);
        for (int delay : {20000, 40000, 60000, 60000}) {
            client.updateSource();
            QCOMPARE(client.m_retryTimer.interval(), delay);
        }
        client.setLocalUrl("/cached-wallpaper.jpg");
        client.updateSource();
        QCOMPARE(client.m_localPath, QString("/cached-wallpaper.jpg"));
        // A successful cached response stops retries and resets the backoff.
        auto cached = new CachedProvider(client.m_identifier, {}, &client);
        connect(cached, &PotdProvider::finished, &client, &PotdClient::slotFinished);
        QTRY_VERIFY(!client.m_retryTimer.isActive());
        QCOMPARE(client.m_retrySeconds, 5);
    }
};
QTEST_GUILESS_MAIN(RecoveryTest)
#include "recovery_test.moc"
