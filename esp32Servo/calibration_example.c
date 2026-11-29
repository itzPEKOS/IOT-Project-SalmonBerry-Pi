
#include <ESP32Servo.h>

#define SERVO_PIN 4

Servo myServo;

// Servo settings
const int STOP_VALUE = 92;
const int CW_SPEED = 90;
const int CCW_SPEED = 100;

// Calibration rates (% of revolution per second)
float CW_RATE = 40.0;
float CCW_RATE = 38.5;

// Desired rotation amount
float rotationPercent = 50.0;

void setup() {
  Serial.begin(115200);
  Serial.setTimeout(100);

  myServo.setPeriodHertz(50);
  myServo.attach(SERVO_PIN, 500, 2400);
  myServo.write(STOP_VALUE);

  Serial.println("Servo Calibration");
  Serial.println("Enter c = Clockwise");
  Serial.println("Enter a = Counterclockwise");
}

void loop() {
  if (Serial.available()) {
    String input = Serial.readStringUntil('\n');
    input.trim();

    if (input == "c" || input == "a") {

      bool clockwise = (input == "c");

      Serial.println(
        clockwise ? "Clockwise selected" : "Counterclockwise selected"
      );

      float oldRate = clockwise ? CW_RATE : CCW_RATE;

      Serial.print("Current rate: ");
      Serial.print(oldRate);
      Serial.println("% per second");

      Serial.println("Enter new rate or press Enter to keep current rate:");

      // Wait for input, but allow Enter with no number
      while (!Serial.available()) {
        delay(10);
      }

      String rateInput = Serial.readStringUntil('\n');
      rateInput.trim();

      float rate = oldRate;

      if (rateInput.length() > 0) {
        float newRate = rateInput.toFloat();

        if (newRate > 0 && newRate <= 100) {
          rate = newRate;

          if (clockwise) {
            CW_RATE = rate;
          } else {
            CCW_RATE = rate;
          }
        } else {
          Serial.println("Invalid rate. Keeping previous rate.");
        }
      }

      Serial.print("Using rate: ");
      Serial.print(rate);
      Serial.println("% per second");

      // Calculate duration
      unsigned long duration =
          (rotationPercent / rate) * 1000.0;

      Serial.print("Rotation: ");
      Serial.print(rotationPercent);
      Serial.println("%");

      Serial.print("Duration: ");
      Serial.print(duration);
      Serial.println(" ms");

      // Execute movement
      myServo.write(clockwise ? CW_SPEED : CCW_SPEED);
      delay(duration);
      myServo.write(STOP_VALUE);

      Serial.println("Movement finished");
    }
  }
}
