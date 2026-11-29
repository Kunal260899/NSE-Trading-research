from trading_assistant.simulate import run_demo


if __name__ == "__main__":
    print("NSE Trading Assistant - observation mode")
    print("Running simulated tick/candle pipeline. No broker connection or orders.\n")
    run_demo()
